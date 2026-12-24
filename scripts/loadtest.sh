#!/usr/bin/env bash
# Нагрузочный тест API в разных конфигурациях пода (эмуляция типов инстансов).
# API запускается с лимитом --cpus и числом воркеров uvicorn, Locust - в
# отдельном контейнере той же docker-сети (несколько процессов Locust). Итог: reports/benchmark/http_<tag>.json.
#
#   scripts/loadtest.sh                        # все конфигурации
#   CONFIGS="1:1" USERS="16 64" scripts/loadtest.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${IMAGE:-credit-scoring-api:local}"
MODEL="${MODEL:-/app/models/onnx/model_pruned_int8.onnx}"
LOCUST_IMAGE="${LOCUST_IMAGE:-locustio/locust:2.48.0}"
CONFIGS="${CONFIGS:-0.5:1 1:1 2:1 2:2 4:4}"   # vCPU:воркеры uvicorn
USERS="${USERS:-8 32 96}"
DURATION="${DURATION:-30s}"
TAG="${TAG:-docker}"
# Генератор нагрузки не должен быть узким местом: Locust в несколько процессов.
LOCUST_CPUS="${LOCUST_CPUS:-4}"
NETWORK=credit-loadtest
OUT="$ROOT/reports/benchmark"
WORK="$(mktemp -d)"
trap 'docker rm -f credit-api-loadtest >/dev/null 2>&1 || true; docker network rm "$NETWORK" >/dev/null 2>&1 || true; rm -rf "$WORK"' EXIT

docker network create "$NETWORK" >/dev/null 2>&1 || true
mkdir -p "$OUT"
echo "[]" >"$WORK/results.json"

for config in $CONFIGS; do
  cpus="${config%%:*}"
  workers="${config##*:}"
  label="${cpus}vcpu-${workers}w"
  docker rm -f credit-api-loadtest >/dev/null 2>&1 || true
  docker run -d --name credit-api-loadtest --network "$NETWORK" \
    --cpus "$cpus" --memory 1g \
    -e MODEL_A_PATH="$MODEL" -e ORT_INTRA_OP_THREADS=1 \
    -e PREDICTION_LOG_SAMPLE_RATE=0.1 -e LOG_LEVEL=WARNING \
    "$IMAGE" uvicorn credit_scoring.serving.app:app --host 0.0.0.0 --port 8000 \
    --no-access-log --workers "$workers" >/dev/null

  for _ in $(seq 1 60); do
    if docker exec credit-api-loadtest python -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=1)" \
      >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done

  for users in $USERS; do
    echo "== $label, users=$users"
    docker run --rm --network "$NETWORK" --cpus "$LOCUST_CPUS" \
      -v "$ROOT/loadtest:/mnt/loadtest:ro" \
      -v "$ROOT/tests/fixtures:/mnt/fixtures:ro" \
      -v "$WORK:/mnt/out" \
      -e LOADTEST_SAMPLE=/mnt/fixtures/credit_sample.csv \
      "$LOCUST_IMAGE" -f /mnt/loadtest/locustfile.py \
      --host http://credit-api-loadtest:8000 --headless \
      --processes "$LOCUST_CPUS" \
      --users "$users" --spawn-rate "$users" --run-time "$DURATION" \
      --csv "/mnt/out/${label}_${users}" --only-summary >/dev/null 2>&1 || true

    python3 - "$WORK" "$label" "$cpus" "$workers" "$users" <<'EOF'
import csv
import json
import sys
from pathlib import Path

work, label, cpus, workers, users = sys.argv[1:]
stats = Path(work) / f"{label}_{users}_stats.csv"
row = next(r for r in csv.DictReader(stats.open()) if r["Name"] == "Aggregated")
requests = int(row["Request Count"])
result = {
    "label": label,
    "cpus": float(cpus),
    "workers": int(workers),
    "users": int(users),
    "requests": requests,
    "rps": float(row["Requests/s"]),
    "p50_ms": float(row["50%"]),
    "p95_ms": float(row["95%"]),
    "p99_ms": float(row["99%"]),
    "error_rate": int(row["Failure Count"]) / max(requests, 1),
}
path = Path(work) / "results.json"
results = json.loads(path.read_text())
results.append(result)
path.write_text(json.dumps(results, indent=2))
print(f"   rps={result['rps']:.0f} p50={result['p50_ms']:.0f}ms "
      f"p95={result['p95_ms']:.0f}ms errors={result['error_rate']:.2%}")
EOF
  done
done

cp "$WORK/results.json" "$OUT/http_${TAG}.json"
echo "Результаты: $OUT/http_${TAG}.json"
