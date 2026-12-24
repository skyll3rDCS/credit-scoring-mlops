"""Мониторинг дрифта: Evidently AI, PSI предсказаний и деградация качества.

Что считается:
- data drift - Evidently DataDriftPreset по сырым и ключевым инженерным
  признакам (K-S / Wasserstein для чисел, хи-квадрат / Jensen-Shannon для
  категорий, тест выбирается Evidently по размеру выборки);
- prediction drift - Evidently ValueDrift и PSI вероятности дефолта;
- target drift - сдвиг доли дефолтов (если метки уже известны);
- performance decay - ROC-AUC на размеченных текущих данных против ROC-AUC
  на отложенном тесте при обучении;
- concept drift - качество упало, а распределения признаков нет: значит
  изменилась зависимость P(default | x), и поможет только переобучение.

Результаты: HTML-отчеты Evidently, JSON-сводка (ее читает DAG переобучения)
и метрики в Prometheus Pushgateway для дашборда и алертов.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from evidently import BinaryClassification, DataDefinition, Dataset, Report
from evidently.metrics import ValueDrift
from evidently.presets import ClassificationPreset, DataDriftPreset

from credit_scoring.config import load_params, models_dir, reports_dir
from credit_scoring.data.features import (
    PAY_STATUS_COLS,
    RAW_FEATURES,
    TARGET,
    add_features,
    normalize_demographics,
)
from credit_scoring.models.metrics import classification_metrics
from credit_scoring.monitoring.psi import population_stability_index, psi_band
from credit_scoring.monitoring.sources import (
    attach_labels,
    load_current_csv,
    load_current_from_loki,
    load_reference,
)
from credit_scoring.serving.predictor import OnnxModel
from credit_scoring.storage import write_text

CATEGORICAL = ["SEX", "EDUCATION", "MARRIAGE"]
ENGINEERED = ["utilization", "n_late_payments", "pay_status_mean", "payment_ratio"]
MONITORED = [*RAW_FEATURES, *ENGINEERED]
PREDICTION = "prediction"


@dataclass
class DriftConfig:
    drift_share_threshold: float
    max_auc_drop: float
    psi_bins: int
    psi_warn: float
    psi_alert: float
    reference_roc_auc: float | None

    @classmethod
    def from_params(cls) -> "DriftConfig":
        params = load_params()["monitoring"]
        reference_auc = params.get("reference_roc_auc")
        if reference_auc is None:
            metrics_path = reports_dir() / "train_metrics.json"
            if metrics_path.exists():
                payload = json.loads(metrics_path.read_text(encoding="utf-8"))
                reference_auc = payload["test_metrics"]["roc_auc"]
        return cls(
            drift_share_threshold=float(params["drift_share_threshold"]),
            max_auc_drop=float(params["max_auc_drop"]),
            psi_bins=int(params["psi_bins"]),
            psi_warn=float(params["psi_warn"]),
            psi_alert=float(params["psi_alert"]),
            reference_roc_auc=reference_auc,
        )


def scored_frame(raw: pd.DataFrame, model: OnnxModel) -> pd.DataFrame:
    """Признаки для мониторинга + вероятность модели (+ метка, если есть)"""
    records = raw[RAW_FEATURES].to_dict(orient="records")
    frame = add_features(normalize_demographics(raw[RAW_FEATURES].copy()))
    out = frame[MONITORED].copy()
    out[CATEGORICAL + PAY_STATUS_COLS] = out[CATEGORICAL + PAY_STATUS_COLS].astype(int)
    out[PREDICTION] = model.predict_proba(records).astype(float)
    if TARGET in raw.columns and raw[TARGET].notna().any():
        out[TARGET] = raw[TARGET].to_numpy()
    return out.reset_index(drop=True)


def _definition(with_target: bool) -> DataDefinition:
    numerical = [c for c in MONITORED if c not in CATEGORICAL] + [PREDICTION]
    classification = None
    if with_target:
        classification = [
            BinaryClassification(
                target=TARGET, prediction_probas=PREDICTION, pos_label=1
            )
        ]
    return DataDefinition(
        numerical_columns=numerical,
        categorical_columns=CATEGORICAL + ([TARGET] if with_target else []),
        classification=classification,
    )


def _column_drift(metrics: list[dict]) -> dict[str, dict]:
    """ValueDrift из снапшота Evidently -> {колонка: score, threshold, drifted}"""
    result = {}
    for metric in metrics:
        config = metric.get("config", {})
        if not config.get("type", "").endswith(":ValueDrift"):
            continue
        method = str(config.get("method", ""))
        threshold = float(config.get("threshold", 0.05))
        score = float(metric["value"])
        drifted = score < threshold if "p_value" in method else score >= threshold
        result[config["column"]] = {
            "method": method,
            "score": score,
            "threshold": threshold,
            "drifted": bool(drifted),
        }
    return result


def run_drift_check(
    reference_raw: pd.DataFrame,
    current_raw: pd.DataFrame,
    model: OnnxModel,
    config: DriftConfig,
    report_dir: Path | None = None,
) -> dict:
    reference = scored_frame(reference_raw, model)
    current = scored_frame(current_raw, model)
    labeled = TARGET in current.columns and current[TARGET].notna().all()

    drift_report = Report(
        [
            DataDriftPreset(
                columns=MONITORED, drift_share=config.drift_share_threshold
            ),
            ValueDrift(column=PREDICTION),
        ]
    )
    ref_ds = Dataset.from_pandas(reference, data_definition=_definition(labeled))
    cur_ds = Dataset.from_pandas(current, data_definition=_definition(labeled))
    drift_snapshot = drift_report.run(cur_ds, ref_ds)
    columns = _column_drift(drift_snapshot.dict()["metrics"])
    feature_columns = {
        name: item for name, item in columns.items() if name in MONITORED
    }
    drifted = sorted(name for name, item in feature_columns.items() if item["drifted"])
    drift_share = len(drifted) / max(1, len(feature_columns))
    data_drift = drift_share >= config.drift_share_threshold

    score_psi = population_stability_index(
        reference[PREDICTION], current[PREDICTION], bins=config.psi_bins
    )
    summary: dict = {
        "timestamp": int(time.time()),
        "model_version": model.model_version,
        "rows": {"reference": len(reference), "current": len(current)},
        "data_drift": {
            "detected": bool(data_drift),
            "share": drift_share,
            "threshold": config.drift_share_threshold,
            "drifted_features": drifted,
            "features": feature_columns,
        },
        "prediction_drift": {
            **columns.get(PREDICTION, {}),
            "psi": score_psi,
            "psi_band": psi_band(score_psi, config.psi_warn, config.psi_alert),
            "mean_reference": float(reference[PREDICTION].mean()),
            "mean_current": float(current[PREDICTION].mean()),
        },
        "performance": None,
        "status": "covariate_shift" if data_drift else "stable",
    }

    snapshots = {"data_drift": drift_snapshot}
    if labeled:
        threshold = model.threshold
        current_metrics = classification_metrics(
            current[TARGET], current[PREDICTION], threshold
        )
        reference_auc = config.reference_roc_auc
        if reference_auc is None:
            reference_auc = classification_metrics(
                reference[TARGET], reference[PREDICTION], threshold
            )["roc_auc"]
        auc_drop = reference_auc - current_metrics["roc_auc"]
        decay = auc_drop > config.max_auc_drop
        concept = decay and not data_drift
        summary["performance"] = {
            "current": current_metrics,
            "reference_roc_auc": reference_auc,
            "auc_drop": auc_drop,
            "max_auc_drop": config.max_auc_drop,
            "decay_detected": bool(decay),
            "concept_drift_detected": bool(concept),
            "target_rate_reference": float(reference[TARGET].mean()),
            "target_rate_current": float(current[TARGET].mean()),
        }
        if concept:
            summary["status"] = "concept_drift"
        elif decay:
            summary["status"] = "covariate_shift_with_decay"
        quality_report = Report([ClassificationPreset()])
        snapshots["model_quality"] = quality_report.run(cur_ds, ref_ds)

    summary["retraining_recommended"] = summary["status"] in (
        "concept_drift",
        "covariate_shift_with_decay",
    ) or (data_drift and summary["prediction_drift"]["psi_band"] == "shift")

    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        summary["reports"] = {}
        for name, snapshot in snapshots.items():
            path = report_dir / f"{name}_report.html"
            snapshot.save_html(str(path))
            summary["reports"][name] = str(path)
    return summary


def push_metrics(
    summary: dict, gateway: str, job: str = "credit_drift_monitor"
) -> None:
    from prometheus_client import CollectorRegistry, Gauge, push_to_gateway

    registry = CollectorRegistry()

    def gauge(name: str, doc: str, labels: tuple[str, ...] = ()):
        return Gauge(name, doc, labels, registry=registry)

    data = summary["data_drift"]
    gauge("credit_drift_share", "Доля признаков с дрифтом").set(data["share"])
    gauge("credit_drift_detected", "1 - дрифт данных обнаружен").set(
        int(data["detected"])
    )
    score = gauge(
        "credit_feature_drift_score", "Статистика дрифта признака", ("feature",)
    )
    flag = gauge("credit_feature_drifted", "1 - признак дрейфует", ("feature",))
    for feature, item in data["features"].items():
        score.labels(feature).set(item["score"])
        flag.labels(feature).set(int(item["drifted"]))
    prediction = summary["prediction_drift"]
    gauge("credit_prediction_psi", "PSI вероятности дефолта").set(prediction["psi"])
    gauge("credit_prediction_mean", "Средняя вероятность", ("dataset",)).labels(
        "current"
    ).set(prediction["mean_current"])
    performance = summary.get("performance")
    if performance:
        gauge(
            "credit_model_roc_auc", "ROC-AUC на размеченных данных", ("window",)
        ).labels("current").set(performance["current"]["roc_auc"])
        gauge("credit_model_auc_drop", "Падение ROC-AUC от эталона").set(
            performance["auc_drop"]
        )
        gauge("credit_concept_drift_detected", "1 - concept drift").set(
            int(performance["concept_drift_detected"])
        )
        gauge("credit_target_rate", "Доля дефолтов", ("dataset",)).labels(
            "current"
        ).set(performance["target_rate_current"])
    gauge("credit_retraining_recommended", "1 - рекомендовано переобучение").set(
        int(summary["retraining_recommended"])
    )
    gauge("credit_drift_rows", "Строк в текущем окне").set(summary["rows"]["current"])
    gauge("credit_drift_last_run_timestamp_seconds", "Время последнего запуска").set(
        summary["timestamp"]
    )
    push_to_gateway(gateway, job=job, registry=registry)


def _print_summary(summary: dict) -> None:
    data = summary["data_drift"]
    prediction = summary["prediction_drift"]
    print(f"Статус: {summary['status']}")
    print(
        f"Data drift: {len(data['drifted_features'])}/{len(data['features'])} признаков "
        f"(доля {data['share']:.2f}, порог {data['threshold']}): {data['drifted_features']}"
    )
    print(f"PSI вероятности: {prediction['psi']:.4f} [{prediction['psi_band']}]")
    performance = summary.get("performance")
    if performance:
        print(
            f"ROC-AUC: {performance['current']['roc_auc']:.4f} "
            f"(эталон {performance['reference_roc_auc']:.4f}, "
            f"падение {performance['auc_drop']:.4f}); concept drift: "
            f"{performance['concept_drift_detected']}"
        )
    print(f"Рекомендовано переобучение: {summary['retraining_recommended']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Мониторинг дрифта (Evidently AI)")
    parser.add_argument("--current", type=Path, help="CSV с текущими заявками")
    parser.add_argument("--loki-url", default=os.environ.get("LOKI_URL"))
    parser.add_argument("--since-hours", type=float, default=24.0)
    parser.add_argument("--labels", type=Path, help="CSV request_id,target для join")
    parser.add_argument(
        "--model",
        type=Path,
        default=Path(
            os.environ.get("MODEL_PATH", models_dir() / "onnx" / "model.onnx")
        ),
    )
    parser.add_argument("--report-dir", type=Path, default=reports_dir() / "drift")
    parser.add_argument(
        "--summary", default=str(reports_dir() / "drift" / "drift_summary.json")
    )
    parser.add_argument("--upload", default=os.environ.get("DRIFT_SUMMARY_URI"))
    parser.add_argument("--pushgateway", default=os.environ.get("PUSHGATEWAY_URL"))
    parser.add_argument("--sample-size", type=int, default=None)
    args = parser.parse_args()

    if args.current:
        current = load_current_csv(args.current)
    elif args.loki_url:
        current = load_current_from_loki(args.loki_url, args.since_hours)
    else:
        parser.error("Нужен --current или --loki-url")
    current = attach_labels(current, args.labels)
    reference = load_reference()
    sample_size = args.sample_size or int(load_params()["monitoring"]["sample_size"])
    if len(reference) > 4 * sample_size:
        reference = reference.sample(n=4 * sample_size, random_state=42)

    summary = run_drift_check(
        reference,
        current,
        OnnxModel.load(args.model),
        DriftConfig.from_params(),
        report_dir=args.report_dir,
    )
    text = json.dumps(summary, ensure_ascii=False, indent=2, default=_json_default)
    write_text(args.summary, text)
    if args.upload:
        write_text(args.upload, text)
    if args.pushgateway:
        push_metrics(summary, args.pushgateway)
    _print_summary(summary)


def _json_default(value):
    if isinstance(value, (np.integer, np.floating, np.bool_)):
        return value.item()
    return str(value)


if __name__ == "__main__":
    main()
