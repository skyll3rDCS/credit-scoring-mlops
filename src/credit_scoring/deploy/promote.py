"""Перевод алиаса champion на модель, успешно выкаченную в production.

Вызывается из CI после canary и пост-деплойного мониторинга. Работает через
REST API MLflow, без пакета mlflow: раннеру не нужны тяжелые зависимости.
Версия ищется по model_version из метаданных ONNX, который отдает /model API.

    python -m credit_scoring.deploy.promote --mlflow-url http://localhost:5000 \\
        --api-url http://localhost:8000
"""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.parse
import urllib.request

MODEL_NAME = "credit-scoring-nn"


def _request(url: str, payload: dict | None = None, method: str | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method or ("POST" if data else "GET"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:  # nosec B310
        body = response.read()
    return json.loads(body) if body else {}


def deployed_model_version(api_url: str) -> str:
    """model_version основной модели (группа A) из /model работающего API."""
    info = _request(f"{api_url.rstrip('/')}/model")
    return info["models"]["A"]["model_version"]


def find_version(mlflow_url: str, name: str, model_version: str) -> str:
    query = urllib.parse.urlencode(
        {
            "filter": f"name='{name}' and tag.model_version='{model_version}'",
            "max_results": 50,
        }
    )
    found = _request(f"{mlflow_url}/api/2.0/mlflow/model-versions/search?{query}")
    versions = [int(item["version"]) for item in found.get("model_versions", [])]
    if not versions:
        raise SystemExit(f"в реестре нет {name} с model_version={model_version}")
    return str(max(versions))


def alias_version(mlflow_url: str, name: str, alias: str) -> str | None:
    query = urllib.parse.urlencode({"name": name, "alias": alias})
    try:
        found = _request(f"{mlflow_url}/api/2.0/mlflow/registered-models/alias?{query}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    return found.get("model_version", {}).get("version")


def set_alias(mlflow_url: str, name: str, alias: str, version: str) -> None:
    _request(
        f"{mlflow_url}/api/2.0/mlflow/registered-models/alias",
        {"name": name, "alias": alias, "version": version},
    )


def promote(mlflow_url: str, name: str, model_version: str) -> dict:
    mlflow_url = mlflow_url.rstrip("/")
    version = find_version(mlflow_url, name, model_version)
    previous = alias_version(mlflow_url, name, "champion")
    if previous == version:
        return {
            "name": name,
            "version": version,
            "previous": previous,
            "changed": False,
        }
    set_alias(mlflow_url, name, "champion", version)
    if previous:
        set_alias(mlflow_url, name, "previous_champion", previous)
    return {"name": name, "version": version, "previous": previous, "changed": True}


def main() -> None:
    parser = argparse.ArgumentParser(description="champion -> выкаченная модель")
    parser.add_argument("--mlflow-url", required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--api-url", help="Взять model_version из /model API")
    target.add_argument("--model-version")
    parser.add_argument("--name", default=MODEL_NAME)
    args = parser.parse_args()

    model_version = args.model_version or deployed_model_version(args.api_url)
    result = promote(args.mlflow_url, args.name, model_version)
    print(json.dumps({"model_version": model_version, **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
