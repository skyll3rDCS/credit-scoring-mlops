"""Настройка MLflow: локально SQLite, в кластере - MLFLOW_TRACKING_URI"""

from __future__ import annotations

import json
import os
from pathlib import Path

import mlflow

from credit_scoring.config import project_root, reports_dir


def configure_tracking(experiment_name: str) -> None:
    root = project_root()
    uri = os.environ.get("MLFLOW_TRACKING_URI")
    if not uri:
        uri = f"sqlite:///{(root / 'mlflow.db').resolve()}"
    mlflow.set_tracking_uri(uri)
    client = mlflow.MlflowClient()
    if client.get_experiment_by_name(experiment_name) is None:
        artifact_location = os.environ.get("MLFLOW_ARTIFACT_LOCATION")
        if not artifact_location and uri.startswith("sqlite"):
            artifacts = (root / "mlartifacts").resolve()
            artifacts.mkdir(parents=True, exist_ok=True)
            artifact_location = artifacts.as_uri()
        client.create_experiment(experiment_name, artifact_location=artifact_location)
    mlflow.set_experiment(experiment_name)


def training_run_id() -> str | None:
    """run_id стадии train: следующие стадии DVC дописывают артефакты в тот же run"""
    path = reports_dir() / "train_metrics.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get("mlflow_run_id")


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
