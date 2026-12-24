"""Собирает PrometheusRule для kube-prometheus-stack из monitoring/prometheus/rules/*.yml.

Один источник правил для docker-compose и Kubernetes. CI запускает с --check.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "monitoring" / "prometheus" / "rules"
OUT = ROOT / "monitoring" / "kubernetes" / "prometheusrules.yaml"
HEADER = "# Сгенерировано scripts/render_prometheus_rules.py из monitoring/prometheus/rules - не редактировать.\n"


def render() -> str:
    documents = []
    for path in sorted(RULES.glob("*.yml")):
        groups = yaml.safe_load(path.read_text(encoding="utf-8"))["groups"]
        documents.append(
            {
                "apiVersion": "monitoring.coreos.com/v1",
                "kind": "PrometheusRule",
                "metadata": {
                    "name": f"credit-scoring-{path.stem}",
                    "labels": {"app.kubernetes.io/part-of": "credit-scoring"},
                },
                "spec": {"groups": groups},
            }
        )
    body = yaml.safe_dump_all(documents, allow_unicode=True, sort_keys=False, width=120)
    return HEADER + body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = render()
    if args.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != content:
            print(
                f"{OUT.relative_to(ROOT)} устарел; запустите scripts/render_prometheus_rules.py",
                file=sys.stderr,
            )
            return 1
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(content, encoding="utf-8")
    print(OUT.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
