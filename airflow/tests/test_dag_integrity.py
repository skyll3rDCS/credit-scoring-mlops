"""Проверка DAG переобучения: импорт без ошибок, структура и шаблоны аргументов.

Запускается в отдельном окружении с Airflow (requirements/airflow.txt):
    AIRFLOW_HOME=$(mktemp -d) pytest airflow/tests
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("airflow")

from airflow.dag_processing.dagbag import DagBag  # noqa: E402

DAGS_DIR = Path(__file__).resolve().parents[1] / "dags"
DAG_ID = "credit_scoring_retraining"


@pytest.fixture(scope="module")
def dag():
    bag = DagBag(dag_folder=str(DAGS_DIR))
    assert not bag.import_errors, bag.import_errors
    return bag.dags[DAG_ID]


def test_structure(dag):
    downstream = {task.task_id: sorted(task.downstream_task_ids) for task in dag.tasks}
    assert downstream == {
        "check_triggers": ["decide", "plan_retrain"],
        "decide": ["no_retrain", "plan_retrain"],
        "no_retrain": [],
        "plan_retrain": ["retrain"],
        "retrain": ["gate_passed"],
        "gate_passed": ["release"],
        "release": [],
    }


def test_schedule_and_limits(dag):
    assert dag.max_active_runs == 1
    assert not dag.catchup
    assert dag.params["force"] is False


def test_pods_are_restricted_and_batch(dag):
    for task_id in ("check_triggers", "retrain", "release"):
        task = dag.get_task(task_id)
        assert task.namespace == "mlops"
        assert task.service_account_name == "trainer"
        assert task.labels["app.kubernetes.io/component"] == "batch"
        assert task.security_context.run_as_non_root
        assert task.container_security_context.capabilities.drop == ["ALL"]
    assert dag.get_task("retrain").node_selector == {"workload": "batch"}
    assert dag.get_task("check_triggers").do_xcom_push


def test_plan_retrain_arguments(dag):
    plan = dag.get_task("plan_retrain").python_callable
    decision = {
        "retrain": True,
        "reasons": ["drift:concept_drift", "new_data"],
        "labeled_batches": ["s3://bucket/labeled/2026-12.csv"],
    }
    arguments = plan(
        decision,
        run_id="scheduled__2026-12-13T15:30:00+00:00",
        params={"reason": "manual"},
    )
    assert arguments[:3] == [
        "retrain",
        "--run-id",
        "scheduled__2026-12-13T15-30-00-00-00",
    ]
    assert arguments.count("--reason") == 2
    assert arguments[-2:] == ["--labeled-batch", "s3://bucket/labeled/2026-12.csv"]


def test_status_callback_pushes_text_format(dag, monkeypatch):
    import urllib.request

    sent = {}

    def fake_urlopen(request, timeout):
        sent["url"], sent["body"] = request.full_url, request.data.decode()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    callback = dag.on_failure_callback
    if isinstance(callback, list):
        callback = callback[0]
    callback({})
    assert sent["url"].endswith("/metrics/job/credit_retraining_dag")
    assert "credit_retraining_last_status 0\n" in sent["body"]


def test_branch(dag):
    decide = dag.get_task("decide").python_callable
    assert decide({"retrain": True}) == "plan_retrain"
    assert decide({"retrain": False}) == "no_retrain"
