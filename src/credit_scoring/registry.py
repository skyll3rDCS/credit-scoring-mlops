"""Реестр моделей MLflow: версии ONNX-моделей и алиасы champion / challenger.

- register - логирует ONNX-модель в run обучения и создает новую версию
  зарегистрированной модели с алиасом (по умолчанию challenger);
- promote - переводит алиас champion на версию после успешного canary/A-B;
- show - текущие версии и алиасы.

Версия хранит теги: вариант, ROC-AUC, model_version из метаданных ONNX и
md5 артефакта из dvc.lock, поэтому по версии в MLflow можно найти данные
и код (git-коммит dvc.lock), на которых она получена.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import mlflow
import onnx
import yaml
from mlflow import MlflowClient

from credit_scoring.config import load_params, models_dir, project_root, reports_dir
from credit_scoring.optimization.onnx_utils import read_metadata
from credit_scoring.tracking import configure_tracking, training_run_id, write_json


def _dvc_md5(path: Path) -> str | None:
    lock = project_root() / "dvc.lock"
    if not lock.exists():
        return None
    relative = str(path.resolve().relative_to(project_root().resolve()))
    stages = yaml.safe_load(lock.read_text(encoding="utf-8")).get("stages", {})
    for stage in stages.values():
        for out in stage.get("outs", []):
            if out.get("path") == relative:
                return out.get("md5")
    return None


def _variant_metrics(variant: str) -> dict:
    path = reports_dir() / "optimization.json"
    if not path.exists():
        return {}
    for item in json.loads(path.read_text(encoding="utf-8"))["variants"]:
        if item["variant"] == variant:
            return item
    return {}


def register(model_path: Path, alias: str) -> dict:
    params = load_params()["train"]
    name = params["registered_model_name"]
    configure_tracking(params["experiment_name"])
    metadata = read_metadata(model_path)
    variant = metadata.get("variant", model_path.stem)
    metrics = _variant_metrics(variant)
    tags = {
        "variant": variant,
        "model_version": metadata.get("model_version", ""),
        "file": model_path.name,
        "dvc_md5": _dvc_md5(model_path) or "",
        "roc_auc": f"{metrics.get('roc_auc', '')}",
        "size_kb": f"{metrics.get('size_kb', '')}",
    }
    run_id = training_run_id()
    with (
        mlflow.start_run(run_id=run_id)
        if run_id
        else mlflow.start_run(run_name="register")
    ):
        info = mlflow.onnx.log_model(
            onnx.load(str(model_path)),
            name=f"onnx_{variant}",
            registered_model_name=name,
            metadata={key: value for key, value in tags.items() if value},
        )
    version = str(info.registered_model_version)
    client = MlflowClient()
    for key, value in tags.items():
        client.set_model_version_tag(name, version, key, value)
    client.set_registered_model_alias(name, alias, version)
    result = {
        "name": name,
        "version": version,
        "alias": alias,
        "run_id": run_id,
        **tags,
    }
    print(f"{name} v{version} -> @{alias} ({variant}, ROC-AUC {tags['roc_auc']})")
    return result


def promote(version: str, alias: str = "champion") -> dict:
    params = load_params()["train"]
    configure_tracking(params["experiment_name"])
    client = MlflowClient()
    name = params["registered_model_name"]
    previous = None
    try:
        previous = client.get_model_version_by_alias(name, alias).version
    except mlflow.exceptions.MlflowException:
        pass
    client.set_registered_model_alias(name, alias, version)
    if previous and previous != version:
        client.set_registered_model_alias(name, "previous_champion", previous)
    print(f"{name}: @{alias} {previous} -> {version}")
    return {"name": name, "alias": alias, "version": version, "previous": previous}


def version_by_model_version(model_version: str) -> str:
    """Номер версии в реестре по model_version из метаданных ONNX (его отдает /model API)."""
    params = load_params()["train"]
    configure_tracking(params["experiment_name"])
    found = MlflowClient().search_model_versions(
        f"name='{params['registered_model_name']}' and tag.model_version='{model_version}'"
    )
    if not found:
        raise SystemExit(f"в реестре нет версии с model_version={model_version}")
    return str(max(int(item.version) for item in found))


def champion_metrics() -> dict | None:
    """ROC-AUC и версия текущего champion или None, если его еще нет"""
    params = load_params()["train"]
    configure_tracking(params["experiment_name"])
    client = MlflowClient()
    try:
        version = client.get_model_version_by_alias(
            params["registered_model_name"], "champion"
        )
    except mlflow.exceptions.MlflowException:
        return None
    auc = version.tags.get("roc_auc")
    return {
        "version": version.version,
        "roc_auc": float(auc) if auc else None,
        "model_version": version.tags.get("model_version"),
        "created_at_ms": version.creation_timestamp,
    }


def show() -> list[dict]:
    params = load_params()["train"]
    configure_tracking(params["experiment_name"])
    client = MlflowClient()
    name = params["registered_model_name"]
    rows = []
    for found in client.search_model_versions(f"name='{name}'"):
        version = client.get_model_version(name, found.version)
        rows.append(
            {
                "version": version.version,
                "aliases": list(version.aliases),
                "variant": version.tags.get("variant"),
                "roc_auc": version.tags.get("roc_auc"),
                "model_version": version.tags.get("model_version"),
            }
        )
    for row in sorted(rows, key=lambda item: int(item["version"])):
        print(row)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Реестр моделей MLflow")
    sub = parser.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register")
    reg.add_argument("--model", type=Path, default=models_dir() / "onnx" / "model.onnx")
    reg.add_argument("--alias", default="challenger")
    reg.add_argument("--output", type=Path, default=None)
    prom = sub.add_parser("promote")
    target = prom.add_mutually_exclusive_group(required=True)
    target.add_argument("--version")
    target.add_argument("--model-version", help="model_version из метаданных ONNX")
    prom.add_argument("--alias", default="champion")
    sub.add_parser("show")
    args = parser.parse_args()

    if args.command == "register":
        result = register(args.model, args.alias)
        if args.output:
            write_json(args.output, result)
    elif args.command == "promote":
        version = args.version or version_by_model_version(args.model_version)
        promote(version, args.alias)
    else:
        show()


if __name__ == "__main__":
    main()
