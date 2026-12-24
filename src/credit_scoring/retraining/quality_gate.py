"""Quality gate: автоматическое тестирование новой модели перед выкаткой.

Проверки кандидата (ONNX-файл после переобучения):
1. конвертация прошла валидацию (reports/onnx_validation.json);
2. ROC-AUC на отложенном тесте не ниже min_roc_auc;
3. ROC-AUC не хуже champion больше чем на max_auc_degradation;
4. p95 латентности одной заявки (признаки + ONNX Runtime) в бюджете;
5. технические инварианты: вероятности конечны и лежат в [0, 1];
6. поведенческий тест: рост просрочки PAY_0 не снижает средний риск.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from credit_scoring.config import data_dir, load_params, models_dir, reports_dir
from credit_scoring.data.features import RAW_FEATURES, TARGET
from credit_scoring.models.metrics import classification_metrics
from credit_scoring.serving.predictor import OnnxModel
from credit_scoring.tracking import write_json


def _latency_p95_ms(
    model: OnnxModel, records: list[dict], iterations: int = 2000
) -> float:
    for record in records[:50]:
        model.predict_proba([record])
    timings = []
    for index in range(iterations):
        record = records[index % len(records)]
        started = time.perf_counter()
        model.predict_proba([record])
        timings.append((time.perf_counter() - started) * 1000)
    return float(np.percentile(timings, 95))


def _monotonic_pay_delay(model: OnnxModel, sample: pd.DataFrame) -> tuple[bool, str]:
    means = []
    for delay in (0, 1, 2, 3):
        shifted = sample.copy()
        shifted["PAY_0"] = delay
        means.append(
            float(model.predict_proba(shifted.to_dict(orient="records")).mean())
        )
    ok = all(later >= earlier - 1e-3 for earlier, later in zip(means, means[1:]))
    return ok, "mean P(default) при PAY_0=0..3: " + ", ".join(f"{m:.3f}" for m in means)


def evaluate_candidate(
    candidate_path: Path,
    test_df: pd.DataFrame,
    params: dict,
    champion: dict | None,
    validation: dict | None,
) -> dict:
    checks: list[dict] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    model = OnnxModel.load(candidate_path)
    records = test_df[RAW_FEATURES].to_dict(orient="records")
    probabilities = model.predict_proba(records)
    metrics = classification_metrics(test_df[TARGET], probabilities, model.threshold)

    if validation is not None:
        check(
            "onnx_validation",
            validation.get("passed", False),
            "reports/onnx_validation.json",
        )
    min_auc = float(params["min_roc_auc"])
    check(
        "min_roc_auc",
        metrics["roc_auc"] >= min_auc,
        f"{metrics['roc_auc']:.4f} >= {min_auc}",
    )
    if champion and champion.get("roc_auc") is not None:
        floor = champion["roc_auc"] - float(params["max_auc_degradation"])
        check(
            "not_worse_than_champion",
            metrics["roc_auc"] >= floor,
            f"{metrics['roc_auc']:.4f} >= {floor:.4f} (champion v{champion['version']})",
        )
    else:
        check("not_worse_than_champion", True, "champion еще не назначен")
    p95 = _latency_p95_ms(model, records)
    budget = float(params["max_p95_latency_ms"])
    check("latency_p95", p95 <= budget, f"{p95:.3f} мс <= {budget} мс")
    finite = bool(np.isfinite(probabilities).all())
    bounded = bool(((probabilities >= 0) & (probabilities <= 1)).all())
    check(
        "probability_range", finite and bounded, f"finite={finite}, in[0,1]={bounded}"
    )
    ok, detail = _monotonic_pay_delay(
        model, test_df[RAW_FEATURES].sample(500, random_state=0)
    )
    check("behavior_pay_delay_monotonic", ok, detail)

    return {
        "candidate": str(candidate_path),
        "model_version": model.model_version,
        "metrics": metrics,
        "latency_p95_ms": p95,
        "champion": champion,
        "checks": checks,
        "passed": all(item["passed"] for item in checks),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Quality gate новой модели")
    parser.add_argument(
        "--candidate", type=Path, default=models_dir() / "onnx" / "model.onnx"
    )
    parser.add_argument("--champion-auc", type=float, default=None)
    parser.add_argument("--use-registry", action="store_true")
    parser.add_argument(
        "--output", type=Path, default=reports_dir() / "quality_gate.json"
    )
    parser.add_argument(
        "--strict", action="store_true", help="Код возврата 1 при провале"
    )
    args = parser.parse_args()

    champion = None
    if args.champion_auc is not None:
        champion = {"version": "cli", "roc_auc": args.champion_auc}
    elif args.use_registry:
        from credit_scoring.registry import champion_metrics

        champion = champion_metrics()
    validation_path = reports_dir() / "onnx_validation.json"
    validation = (
        json.loads(validation_path.read_text(encoding="utf-8"))
        if validation_path.exists()
        else None
    )
    result = evaluate_candidate(
        args.candidate,
        pd.read_csv(data_dir() / "processed" / "test.csv"),
        load_params()["retraining"],
        champion,
        validation,
    )
    write_json(args.output, result)
    for item in result["checks"]:
        print(
            f"[{'OK  ' if item['passed'] else 'FAIL'}] {item['check']}: {item['detail']}"
        )
    print(f"Итог: {'PASSED' if result['passed'] else 'FAILED'}")
    if args.strict and not result["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
