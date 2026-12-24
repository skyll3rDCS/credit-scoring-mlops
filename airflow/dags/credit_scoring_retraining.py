"""Переобучение кредитной скоринговой модели (Airflow 3, KubernetesPodOperator).

Расписание - каждый час в :30, после CronJob мониторинга дрифта (:15).
Большинство запусков заканчиваются на проверке триггеров, тяжелое
обучение стартует только при наличии причины:

    check_triggers ──> decide ──> plan_retrain ──> retrain ──> gate_passed ──> release
                          └────> no_retrain

- check_triggers: сводка дрифта из S3 (data/concept drift, падение качества),
  новые размеченные батчи из манифеста, давность обучения champion в MLflow,
  ручной запуск с force=true (UI или REST API);
- retrain: dvc repro + quality gate + dvc push + MLflow challenger +
  публикация dvc.lock в S3 - все в одном поде (credit_scoring.retraining.run);
- release: repository_dispatch в GitHub -> workflow retrain-release
  (коммит dvc.lock, сборка образа, canary с автооткатом).

Статус запуска уходит в Pushgateway (credit_retraining_last_status), на нем
построен алерт CreditRetrainingPipelineFailed.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from airflow.providers.standard.operators.empty import EmptyOperator
from airflow.sdk import DAG, Param, task
from kubernetes.client import models as k8s

NAMESPACE = os.environ.get("CREDIT_MLOPS_NAMESPACE", "mlops")
TRAINER_IMAGE = (
    "{{ var.value.get('credit_trainer_image', "
    "'cr.yandex/REGISTRY_ID/credit-scoring-trainer:latest') }}"
)
PUSHGATEWAY_URL = os.environ.get(
    "CREDIT_PUSHGATEWAY_URL",
    "http://pushgateway-prometheus-pushgateway.monitoring.svc.cluster.local:9091",
)

POD_SECURITY = k8s.V1PodSecurityContext(
    run_as_non_root=True,
    run_as_user=10001,
    run_as_group=10001,
    fs_group=10001,
    seccomp_profile=k8s.V1SeccompProfile(type="RuntimeDefault"),
)
CONTAINER_SECURITY = k8s.V1SecurityContext(
    allow_privilege_escalation=False,
    capabilities=k8s.V1Capabilities(drop=["ALL"]),
)
ENV_FROM = [
    k8s.V1EnvFromSource(
        config_map_ref=k8s.V1ConfigMapEnvSource(name="credit-scoring-jobs-config")
    ),
    k8s.V1EnvFromSource(secret_ref=k8s.V1SecretEnvSource(name="mlops-s3")),
]
BATCH_NODES = {
    "node_selector": {"workload": "batch"},
    "tolerations": [
        k8s.V1Toleration(
            key="workload", operator="Equal", value="batch", effect="NoSchedule"
        )
    ],
}


def trainer_pod(
    task_id: str, arguments, resources: dict, **kwargs
) -> KubernetesPodOperator:
    """Под из образа trainer в namespace mlops (PSS restricted, без sidecar Istio)."""
    return KubernetesPodOperator(
        task_id=task_id,
        name=f"credit-{task_id.replace('_', '-')}",
        namespace=NAMESPACE,
        image=TRAINER_IMAGE,
        arguments=arguments,
        service_account_name="trainer",
        labels={
            "app.kubernetes.io/name": "credit-retraining",
            "app.kubernetes.io/component": "batch",
        },
        annotations={"sidecar.istio.io/inject": "false"},
        security_context=POD_SECURITY,
        container_security_context=CONTAINER_SECURITY,
        # sidecar для XCom тоже должен проходить PSS restricted namespace mlops
        xcom_sidecar_container_security_context=CONTAINER_SECURITY,
        env_from=ENV_FROM,
        container_resources=k8s.V1ResourceRequirements(
            requests=resources, limits={"memory": resources["memory"]}
        ),
        get_logs=True,
        on_finish_action="delete_succeeded_pod",
        startup_timeout_seconds=600,
        **kwargs,
    )


def push_status(context, status: int) -> None:
    """credit_retraining_last_status: 1 - успех, 0 - ошибка.

    Текстовый формат Prometheus по HTTP: в образе Airflow нет prometheus_client."""
    import time
    import urllib.request

    body = (
        "# TYPE credit_retraining_last_status gauge\n"
        f"credit_retraining_last_status {status}\n"
        "# TYPE credit_retraining_last_dag_run_timestamp_seconds gauge\n"
        f"credit_retraining_last_dag_run_timestamp_seconds {time.time():.0f}\n"
    )
    request = urllib.request.Request(
        f"{PUSHGATEWAY_URL}/metrics/job/credit_retraining_dag",
        data=body.encode(),
        method="PUT",
        headers={"Content-Type": "text/plain; version=0.0.4"},
    )
    try:
        urllib.request.urlopen(
            request, timeout=10
        )  # nosec B310 - внутренний URL из конфигурации
    except OSError as exc:
        print(f"Pushgateway недоступен: {exc}")


with DAG(
    dag_id="credit_scoring_retraining",
    description="Переобучение NN по триггерам дрифта, новых данных и расписания",
    schedule="30 * * * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(hours=3),
    default_args={
        "owner": "ml-platform",
        "retries": 1,
        "retry_delay": timedelta(minutes=5),
    },
    params={
        "force": Param(False, type="boolean", description="Переобучить без триггеров"),
        "reason": Param("manual", type="string", description="Причина ручного запуска"),
    },
    on_success_callback=lambda context: push_status(context, 1),
    on_failure_callback=lambda context: push_status(context, 0),
    tags=["credit-scoring", "mlops", "retraining"],
) as dag:
    check_triggers = trainer_pod(
        "check_triggers",
        arguments=[
            "triggers",
            "--drift-summary",
            "$(DRIFT_SUMMARY_URI)",
            "--labeled-manifest",
            "$(LABELED_MANIFEST_URI)",
            "--use-registry",
            "--force",
            "{{ 'true' if params.force else 'false' }}",
        ],
        resources={"cpu": "250m", "memory": "512Mi"},
        do_xcom_push=True,
        execution_timeout=timedelta(minutes=15),
    )

    @task.branch
    def decide(decision: dict) -> str:
        print(f"Решение: {decision}")
        return "plan_retrain" if decision.get("retrain") else "no_retrain"

    @task
    def plan_retrain(decision: dict, **context) -> list[str]:
        run_id = "".join(
            ch if ch.isalnum() or ch in "-_." else "-" for ch in context["run_id"]
        )
        arguments = ["retrain", "--run-id", run_id]
        for reason in decision.get("reasons") or [context["params"]["reason"]]:
            arguments += ["--reason", reason]
        for uri in decision.get("labeled_batches") or []:
            arguments += ["--labeled-batch", uri]
        return arguments

    plan = plan_retrain(check_triggers.output)
    retrain = trainer_pod(
        "retrain",
        arguments=plan,
        resources={"cpu": "4", "memory": "8Gi"},
        do_xcom_push=True,
        retries=0,
        execution_timeout=timedelta(hours=2),
        **BATCH_NODES,
    )

    @task.short_circuit
    def gate_passed(result: dict) -> bool:
        print(
            f"Quality gate: {result.get('gate_passed')}, провалены: {result.get('failed_checks')}"
        )
        return bool(result.get("gate_passed"))

    release = trainer_pod(
        "release",
        arguments=[
            "python",
            "-m",
            "credit_scoring.retraining.release",
            "--payload",
            "{{ ti.xcom_pull(task_ids='retrain') | tojson }}",
        ],
        resources={"cpu": "100m", "memory": "256Mi"},
        env_vars=[
            k8s.V1EnvVar(
                name="GITHUB_TOKEN",
                value_from=k8s.V1EnvVarSource(
                    secret_key_ref=k8s.V1SecretKeySelector(
                        name="github-release", key="GITHUB_TOKEN"
                    )
                ),
            )
        ],
        execution_timeout=timedelta(minutes=10),
    )

    no_retrain = EmptyOperator(task_id="no_retrain")

    decide(check_triggers.output) >> [plan, no_retrain]
    gate_passed(retrain.output) >> release
