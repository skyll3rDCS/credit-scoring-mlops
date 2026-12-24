"""Решение о переобучении.

Триггеры (достаточно любого):
- drift - сводка мониторинга рекомендует переобучение (concept drift или
  covariate shift с падением качества, либо сильный сдвиг вероятностей);
- performance - ROC-AUC на размеченных данных упал больше допустимого;
- new_data - накопилось достаточно новых размеченных заявок;
- schedule - модель не переобучалась дольше max_days_without_training;
- manual - ручной запуск DAG с force=true.
"""

from __future__ import annotations

import argparse
import json
import time

from credit_scoring.config import load_params
from credit_scoring.storage import exists, read_text, write_text


def decide_retraining(
    drift_summary: dict | None,
    new_labeled_rows: int,
    days_since_training: float | None,
    params: dict,
    force: bool = False,
) -> dict:
    reasons: list[str] = []
    if force:
        reasons.append("manual")
    if drift_summary:
        if drift_summary.get("retraining_recommended"):
            reasons.append(f"drift:{drift_summary.get('status', 'unknown')}")
        performance = drift_summary.get("performance") or {}
        if performance.get("decay_detected") and "performance" not in reasons:
            reasons.append("performance")
    if new_labeled_rows >= int(params["min_new_labeled_rows"]):
        reasons.append("new_data")
    if days_since_training is not None and days_since_training >= float(
        params["max_days_without_training"]
    ):
        reasons.append("schedule")
    return {
        "retrain": bool(reasons),
        "reasons": reasons,
        "new_labeled_rows": int(new_labeled_rows),
        "days_since_training": days_since_training,
        "drift_status": (drift_summary or {}).get("status"),
        "decided_at": int(time.time()),
    }


def pending_batches(manifest: dict, used: list[str]) -> list[dict]:
    """Батчи из манифеста разметки, которые еще не вошли в обучение.

    Манифест пишет процесс разметки: {"batches": [{"uri": "s3://...", "rows": N}]}.
    Использованные батчи перечислены в params.yaml (data.labeled_batches)
    текущего образа, поэтому после релиза переобученной модели триггер
    new_data не срабатывает повторно на тех же данных."""
    return [
        batch
        for batch in manifest.get("batches", [])
        if batch.get("uri") not in set(used)
    ]


def _days_since(timestamp: float | None) -> float | None:
    if timestamp is None:
        return None
    return (time.time() - timestamp) / 86400


def main() -> None:
    parser = argparse.ArgumentParser(description="Решение о переобучении")
    parser.add_argument("--drift-summary", help="Путь или s3:// к drift_summary.json")
    parser.add_argument("--new-rows", type=int, default=0)
    parser.add_argument(
        "--labeled-manifest",
        help='Путь или s3:// к JSON {"batches": [{"uri": ..., "rows": N}]} от процесса разметки',
    )
    parser.add_argument(
        "--last-trained-at", type=float, help="Unix time последнего обучения"
    )
    parser.add_argument(
        "--use-registry", action="store_true", help="Взять время champion из MLflow"
    )
    parser.add_argument(
        "--force",
        nargs="?",
        const="true",
        default="false",
        help="Ручной запуск: --force или --force true|false (удобно для шаблонов DAG)",
    )
    parser.add_argument("--output", default="reports/retraining_decision.json")
    args = parser.parse_args()

    drift_summary = None
    if args.drift_summary and exists(args.drift_summary):
        drift_summary = json.loads(read_text(args.drift_summary))
    params = load_params()
    new_rows = args.new_rows
    batches: list[dict] = []
    if args.labeled_manifest and exists(args.labeled_manifest):
        manifest = json.loads(read_text(args.labeled_manifest))
        batches = pending_batches(manifest, params["data"].get("labeled_batches") or [])
        new_rows += sum(int(batch.get("rows", 0)) for batch in batches)
    last_trained = args.last_trained_at
    if last_trained is None and args.use_registry:
        from credit_scoring.registry import champion_metrics

        champion = champion_metrics()
        if champion:
            last_trained = champion["created_at_ms"] / 1000

    decision = decide_retraining(
        drift_summary,
        new_rows,
        _days_since(last_trained),
        params["retraining"],
        force=str(args.force).lower() in ("1", "true", "yes"),
    )
    decision["labeled_batches"] = [batch["uri"] for batch in batches]
    write_text(args.output, json.dumps(decision, ensure_ascii=False, indent=2))
    print(json.dumps(decision, ensure_ascii=False))


if __name__ == "__main__":
    main()
