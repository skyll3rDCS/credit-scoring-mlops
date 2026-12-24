"""Передача переобученной модели в CI: repository_dispatch "retrain-release".

Workflow retrain-release по run_id забирает dvc.lock и params.yaml из
REPORTS_URI/runs/<run_id>/, открывает PR (или коммитит в main) и запускает
сборку образа и canary-выкладку. Токен (fine-grained PAT с contents:write)
берется из секрета github-release в namespace mlops.

    python -m credit_scoring.retraining.release --payload '{"run_id": ..., ...}'
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

API_URL = "https://api.github.com"
EVENT_TYPE = "retrain-release"


def build_dispatch(result: dict) -> dict:
    if not result.get("gate_passed"):
        raise ValueError("кандидат не прошел quality gate - релиз не создается")
    registry = result.get("registry") or {}
    return {
        "event_type": EVENT_TYPE,
        "client_payload": {
            "run_id": result["run_id"],
            "artifacts_uri": result.get("artifacts_uri", ""),
            "model_version": result.get("model_version", ""),
            "roc_auc": round(float(result.get("candidate_roc_auc") or 0), 4),
            "reasons": ",".join(result.get("reasons") or []),
            "registry_version": str(registry.get("version", "")),
        },
    }


def dispatch(repository: str, token: str, body: dict) -> int:
    request = urllib.request.Request(
        f"{API_URL}/repos/{repository}/dispatches",
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "credit-scoring-retraining",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310
        return response.status


def main() -> None:
    parser = argparse.ArgumentParser(
        description="repository_dispatch для релиза модели"
    )
    parser.add_argument(
        "--payload", required=True, help="result.json переобучения (JSON-строка)"
    )
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    body = build_dispatch(json.loads(args.payload))
    print(json.dumps(body, ensure_ascii=False))
    if args.dry_run:
        return
    token = os.environ.get("GITHUB_TOKEN")
    if not token or not args.repository:
        sys.exit("нужны GITHUB_TOKEN и GITHUB_REPOSITORY")
    status = dispatch(args.repository, token, body)
    print(f"repository_dispatch {EVENT_TYPE} -> {args.repository}: HTTP {status}")


if __name__ == "__main__":
    main()
