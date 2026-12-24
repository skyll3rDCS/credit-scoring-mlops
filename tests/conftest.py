from __future__ import annotations

import csv
from pathlib import Path

import pytest

SAMPLE = Path(__file__).parent / "fixtures" / "credit_sample.csv"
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


@pytest.fixture(scope="session")
def sample_records() -> list[dict]:
    with SAMPLE.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [
        {
            name: int(float(value)) if name in INTEGER_FEATURES else float(value)
            for name, value in row.items()
            if name not in ("default.payment.next.month", "ID")
        }
        for row in rows
    ]
