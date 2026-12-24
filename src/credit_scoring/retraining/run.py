"""Переобучение и quality gate в одном запуске (под KubernetesPodOperator).

Новый dvc.lock существует только внутри пода, поэтому обучение, проверка и
публикация выполняются вместе:

1. (опционально) новые размеченные батчи добавляются в params.yaml;
2. dvc pull -> dvc repro optimize (данные, обучение, ONNX, оптимизация);
3. quality gate кандидата против champion из MLflow;
4. если gate пройден: dvc push, регистрация версии с алиасом challenger;
5. dvc.lock, params.yaml и отчеты публикуются в REPORTS_URI/runs/<run_id>/ -
   оттуда workflow retrain-release коммитит dvc.lock и собирает образ;
6. метрики запуска уходят в Pushgateway, итог - в result.json (XCom).

    python -m credit_scoring.retraining.run --reason drift:concept_drift \\
        --labeled-batch s3://bucket/labeled/2026-12.csv
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - запускаем только dvc с фиксированными аргументами
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from credit_scoring.config import project_root, reports_dir
from credit_scoring.storage import write_text

PUBLISHED_FILES = (
    "dvc.lock",
    "params.yaml",
    "reports/train_metrics.json",
    "reports/onnx_validation.json",
    "reports/optimization.json",
    "reports/quality_gate.json",
)


def add_labeled_batches(params_path: Path, batches: list[str]) -> list[str]:
    """Дописывает новые URI батчей в data.labeled_batches без дублей."""
    params = yaml.safe_load(params_path.read_text(encoding="utf-8"))
    current = list(params["data"].get("labeled_batches") or [])
    added = [uri for uri in batches if uri not in current]
    if added:
        params["data"]["labeled_batches"] = current + added
        params_path.write_text(
            yaml.safe_dump(params, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    return added


def _dvc(*args: str, check: bool = True) -> int:
    command = ["dvc", *args]
    print("$", " ".join(command), flush=True)
    return subprocess.run(
        command, check=check, cwd=project_root()
    ).returncode  # nosec B603


def _champion() -> dict | None:
    if not os.environ.get("MLFLOW_TRACKING_URI"):
        return None
    from credit_scoring.registry import champion_metrics

    return champion_metrics()


def _publish(base_uri: str, result: dict) -> str:
    target = f"{base_uri.rstrip('/')}/runs/{result['run_id']}"
    root = project_root()
    for relative in PUBLISHED_FILES:
        path = root / relative
        if path.exists():
            write_text(
                f"{target}/{Path(relative).name}", path.read_text(encoding="utf-8")
            )
    write_text(
        f"{target}/result.json", json.dumps(result, ensure_ascii=False, indent=2)
    )
    write_text(
        f"{base_uri.rstrip('/')}/runs/latest.json",
        json.dumps(result, ensure_ascii=False),
    )
    return target


def _push_metrics(gateway: str, result: dict, duration: float) -> None:
    from prometheus_client import CollectorRegistry, Gauge, push_to_gateway

    registry = CollectorRegistry()
    Gauge(
        "credit_retraining_last_run_timestamp_seconds",
        "Время окончания переобучения",
        registry=registry,
    ).set(time.time())
    Gauge(
        "credit_retraining_duration_seconds",
        "Длительность переобучения",
        registry=registry,
    ).set(duration)
    Gauge(
        "credit_retraining_gate_passed",
        "1 - кандидат прошел quality gate",
        registry=registry,
    ).set(1 if result["gate_passed"] else 0)
    if result.get("candidate_roc_auc") is not None:
        Gauge(
            "credit_retraining_candidate_roc_auc",
            "ROC-AUC кандидата на тесте",
            registry=registry,
        ).set(result["candidate_roc_auc"])
    push_to_gateway(gateway, job="credit_retraining", registry=registry)


def run(args: argparse.Namespace) -> dict:
    started = time.time()
    root = project_root()
    run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    added = add_labeled_batches(root / "params.yaml", args.labeled_batch)

    if not args.skip_pull:
        # кеш прошлых стадий: без изменений dvc repro их не пересчитывает
        _dvc("pull", "--remote", args.remote, "download", "prepare", check=False)
    repro = ["repro", "optimize"] + (["--force"] if args.force else [])
    _dvc(*repro)

    import pandas as pd

    from credit_scoring.config import data_dir, load_params, models_dir
    from credit_scoring.retraining.quality_gate import evaluate_candidate
    from credit_scoring.tracking import write_json

    champion = _champion()
    validation_path = reports_dir() / "onnx_validation.json"
    gate = evaluate_candidate(
        models_dir() / "onnx" / "model.onnx",
        pd.read_csv(data_dir() / "processed" / "test.csv"),
        load_params()["retraining"],
        champion,
        (
            json.loads(validation_path.read_text(encoding="utf-8"))
            if validation_path.exists()
            else None
        ),
    )
    write_json(reports_dir() / "quality_gate.json", gate)
    for item in gate["checks"]:
        print(
            f"[{'OK  ' if item['passed'] else 'FAIL'}] {item['check']}: {item['detail']}"
        )

    registry = None
    if gate["passed"]:
        if not args.skip_push:
            _dvc("push", "--remote", args.remote)
        if os.environ.get("MLFLOW_TRACKING_URI") and not args.skip_register:
            from credit_scoring.registry import register

            registry = register(
                models_dir() / "onnx" / "model.onnx", alias="challenger"
            )

    result = {
        "run_id": run_id,
        "reasons": args.reason,
        "labeled_batches_added": added,
        "gate_passed": gate["passed"],
        "failed_checks": [
            item["check"] for item in gate["checks"] if not item["passed"]
        ],
        "candidate_roc_auc": gate["metrics"]["roc_auc"],
        "champion": champion,
        "model_version": gate["model_version"],
        "registry": registry,
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if args.reports_uri:
        result["artifacts_uri"] = _publish(args.reports_uri, result)
    if args.pushgateway:
        try:
            _push_metrics(args.pushgateway, result, time.time() - started)
        except OSError as exc:
            print(f"Pushgateway недоступен: {exc}", file=sys.stderr)
    write_json(args.output, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Переобучение + quality gate + публикация"
    )
    parser.add_argument(
        "--reason", action="append", default=[], help="Причина (из triggers)"
    )
    parser.add_argument("--labeled-batch", action="append", default=[])
    parser.add_argument("--run-id", default=os.environ.get("RETRAIN_RUN_ID"))
    parser.add_argument("--remote", default=os.environ.get("DVC_REMOTE", "yandex"))
    parser.add_argument("--reports-uri", default=os.environ.get("REPORTS_URI"))
    parser.add_argument("--pushgateway", default=os.environ.get("PUSHGATEWAY_URL"))
    parser.add_argument(
        "--output", type=Path, default=reports_dir() / "retraining_result.json"
    )
    parser.add_argument("--force", action="store_true", help="dvc repro --force")
    parser.add_argument("--skip-pull", action="store_true")
    parser.add_argument("--skip-push", action="store_true")
    parser.add_argument("--skip-register", action="store_true")
    parser.add_argument(
        "--strict", action="store_true", help="Код 2, если gate не пройден"
    )
    args = parser.parse_args()

    result = run(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.strict and not result["gate_passed"]:
        sys.exit(2)


if __name__ == "__main__":
    main()
