"""Нагрузка на API кредитного скоринга.

Каждый виртуальный пользователь отправляет заявки случайных клиентов из
выборки без пауз (замкнутая модель нагрузки), поэтому RPS при фиксированном
числе пользователей показывает предельную пропускную способность пода.

    locust -f loadtest/locustfile.py --host http://localhost:8000
"""

from __future__ import annotations

import csv
import os
import random
import uuid
from pathlib import Path

from locust import FastHttpUser, constant, task

RAW_FEATURES = [
    "LIMIT_BAL",
    "SEX",
    "EDUCATION",
    "MARRIAGE",
    "AGE",
    "PAY_0",
    "PAY_2",
    "PAY_3",
    "PAY_4",
    "PAY_5",
    "PAY_6",
    *[f"BILL_AMT{i}" for i in range(1, 7)],
    *[f"PAY_AMT{i}" for i in range(1, 7)],
]
INTEGER_FEATURES = {
    "SEX",
    "EDUCATION",
    "MARRIAGE",
    "AGE",
    "PAY_0",
    "PAY_2",
    "PAY_3",
    "PAY_4",
    "PAY_5",
    "PAY_6",
}

SAMPLE_PATH = Path(
    os.getenv(
        "LOADTEST_SAMPLE",
        Path(__file__).parents[1] / "tests/fixtures/credit_sample.csv",
    )
)
BATCH_SHARE = float(os.getenv("LOADTEST_BATCH_SHARE", "0"))
BATCH_SIZE = int(os.getenv("LOADTEST_BATCH_SIZE", "50"))


def _load_records() -> list[dict]:
    with SAMPLE_PATH.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [
        {
            name: (
                int(float(row[name])) if name in INTEGER_FEATURES else float(row[name])
            )
            for name in RAW_FEATURES
        }
        for row in rows
    ]


RECORDS = _load_records()


class ScoringUser(FastHttpUser):
    wait_time = constant(0)

    @task
    def score(self) -> None:
        if BATCH_SHARE and random.random() < BATCH_SHARE:  # nosec B311
            records = [
                {**random.choice(RECORDS), "client_id": uuid.uuid4().hex}  # nosec B311
                for _ in range(BATCH_SIZE)
            ]
            self.client.post(
                "/predict/batch", json={"records": records}, name="/predict/batch"
            )
            return
        payload = {
            **random.choice(RECORDS),
            "client_id": uuid.uuid4().hex,
        }  # nosec B311
        with self.client.post(
            "/predict", json=payload, name="/predict", catch_response=True
        ) as response:
            if response.status_code != 200:
                response.failure(f"HTTP {response.status_code}")
            elif not 0.0 <= response.json()["probability"] <= 1.0:
                response.failure("probability out of range")
