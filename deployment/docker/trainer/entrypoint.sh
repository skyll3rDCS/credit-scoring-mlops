#!/bin/sh
# Точка входа образа trainer.
#   retrain    - dvc repro -> quality gate -> dvc push -> MLflow challenger -> S3
#   drift      - отчет Evidently и метрики дрифта в Pushgateway
#   triggers   - решение о переобучении (результат в /airflow/xcom/return.json)
#   gate       - quality gate новой модели против champion
#   benchmark  - бенчмарк инференса на текущей ноде
#   <команда>  - выполнить как есть
set -eu

DVC_REMOTE="${DVC_REMOTE:-yandex}"
XCOM_DIR="${XCOM_DIR:-/airflow/xcom}"

xcom() {
    if [ -d "$XCOM_DIR" ] || mkdir -p "$XCOM_DIR" 2>/dev/null; then
        cp "$1" "$XCOM_DIR/return.json"
    fi
}

case "${1:-retrain}" in
    retrain)
        # dvc repro + quality gate + dvc push + MLflow challenger + публикация
        # dvc.lock в REPORTS_URI/runs/<id> (см. credit_scoring.retraining.run)
        shift || true
        python -m credit_scoring.retraining.run "$@" \
            --output reports/retraining_result.json
        xcom reports/retraining_result.json
        ;;
    drift)
        shift
        # эталонная выборка (train.csv) и модель той версии, что в dvc.lock образа
        dvc pull --remote "$DVC_REMOTE" prepare export_onnx
        python -m credit_scoring.monitoring.drift "$@" --summary reports/drift/drift_summary.json
        xcom reports/drift/drift_summary.json
        ;;
    triggers)
        shift
        python -m credit_scoring.retraining.triggers "$@" --output reports/retraining_decision.json
        xcom reports/retraining_decision.json
        ;;
    gate)
        shift
        dvc pull --remote "$DVC_REMOTE" || true
        python -m credit_scoring.retraining.quality_gate "$@" --output reports/quality_gate.json
        xcom reports/quality_gate.json
        ;;
    benchmark)
        shift
        dvc pull --remote "$DVC_REMOTE" prepare export_onnx optimize
        python -m credit_scoring.optimization.benchmark "$@"
        ;;
    *)
        exec "$@"
        ;;
esac
