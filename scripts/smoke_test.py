"""Smoke-тест развернутого API (CI после выкладки, локальный docker compose).

Проверяет /health, /ready, /model, /predict и /predict/batch на типичной
заявке, корректность ответа и латентность. Только стандартная библиотека.

    python scripts/smoke_test.py --url http://localhost:8000 [--header x-canary=always]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

RECORD = {
    "LIMIT_BAL": 200000,
    "SEX": 2,
    "EDUCATION": 2,
    "MARRIAGE": 1,
    "AGE": 35,
    "PAY_0": 0,
    "PAY_2": 0,
    "PAY_3": 0,
    "PAY_4": 0,
    "PAY_5": 0,
    "PAY_6": 0,
    "BILL_AMT1": 50000,
    "BILL_AMT2": 48000,
    "BILL_AMT3": 46000,
    "BILL_AMT4": 44000,
    "BILL_AMT5": 42000,
    "BILL_AMT6": 40000,
    "PAY_AMT1": 2000,
    "PAY_AMT2": 2000,
    "PAY_AMT3": 2000,
    "PAY_AMT4": 2000,
    "PAY_AMT5": 2000,
    "PAY_AMT6": 2000,
}
RISKY = {**RECORD, "PAY_0": 3, "PAY_2": 2, "PAY_3": 2, "PAY_AMT1": 0, "PAY_AMT2": 0}


def call(
    base: str, path: str, headers: dict, payload: dict | None = None
) -> tuple[dict, float]:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        base.rstrip("/") + path,
        data=data,
        method="POST" if data else "GET",
        headers={"Content-Type": "application/json", **headers},
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=10) as response:  # nosec B310
        body = json.loads(response.read())
    return body, (time.perf_counter() - started) * 1000


def wait_ready(base: str, headers: dict, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            body, _ = call(base, "/ready", headers)
            if body.get("model_loaded"):
                return
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise SystemExit(f"API не готов за {timeout:.0f} с")
        time.sleep(2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-тест credit scoring API")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--header", action="append", default=[], help="name=value")
    parser.add_argument("--wait", type=float, default=60, help="Ожидание /ready, с")
    parser.add_argument("--max-latency-ms", type=float, default=500)
    args = parser.parse_args()
    headers = dict(item.split("=", 1) for item in args.header)

    failures: list[str] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        print(f"[{'OK  ' if condition else 'FAIL'}] {name} {detail}")
        if not condition:
            failures.append(name)

    wait_ready(args.url, headers, args.wait)
    health, _ = call(args.url, "/health", headers)
    check("health", health.get("status") == "ok", str(health))
    info, _ = call(args.url, "/model", headers)
    check(
        "model info", bool(info.get("models")), f"track={info.get('deployment_track')}"
    )

    safe, latency = call(
        args.url, "/predict", headers, {**RECORD, "client_id": "smoke-1"}
    )
    check(
        "predict schema",
        {"probability", "prediction", "model_version", "variant"} <= safe.keys(),
    )
    check(
        "probability range",
        0.0 <= safe["probability"] <= 1.0,
        f"{safe['probability']:.4f}",
    )
    check("latency", latency <= args.max_latency_ms, f"{latency:.1f} мс")

    risky, _ = call(args.url, "/predict", headers, {**RISKY, "client_id": "smoke-1"})
    check(
        "risk ordering",
        risky["probability"] > safe["probability"],
        f"просрочки {risky['probability']:.3f} > без просрочек {safe['probability']:.3f}",
    )
    batch, _ = call(args.url, "/predict/batch", headers, {"records": [RECORD, RISKY]})
    check("batch", len(batch.get("predictions", [])) == 2)

    if failures:
        sys.exit(f"Smoke-тест провален: {', '.join(failures)}")
    print("Smoke-тест пройден")


if __name__ == "__main__":
    main()
