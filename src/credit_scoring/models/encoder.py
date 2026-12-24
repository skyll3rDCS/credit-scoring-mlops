"""Кодирование признаков в плотную float32-матрицу для нейросети и ONNX.

Энкодер намеренно написан на numpy/pandas без sklearn: тот же код работает
в обучении, в сервисе инференса и в джобе мониторинга. Сервису нужен только
numpy (encode_records), pandas импортируется лениво в эталонном пути. Параметры
сохраняются в JSON и кладутся в метаданные ONNX-файла, поэтому модель самодостаточна.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from credit_scoring.data.schema import (
    AGE_BINS,
    AGE_LABELS,
    BILL_COLS,
    CATEGORICAL_FEATURES,
    NUMERIC_FEATURES,
    PAY_AMT_COLS,
    PAY_STATUS_COLS,
    RAW_FEATURES,
)

if TYPE_CHECKING:
    import pandas as pd

LOG_FEATURES = [
    "LIMIT_BAL",
    *BILL_COLS,
    *PAY_AMT_COLS,
    "bill_amt_mean",
    "bill_amt_std",
    "pay_amt_mean",
    "bill_trend",
]


def signed_log1p(values: np.ndarray) -> np.ndarray:
    return np.sign(values) * np.log1p(np.abs(values))


def _to_float(value) -> float:
    if value is None:
        return math.nan
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def _codes(values: np.ndarray) -> np.ndarray:
    return np.array(
        [None if math.isnan(value) else str(int(value)) for value in values],
        dtype=object,
    )


@dataclass
class FeatureEncoder:
    numeric: list[str] = field(default_factory=lambda: list(NUMERIC_FEATURES))
    log_features: list[str] = field(default_factory=lambda: list(LOG_FEATURES))
    categorical: list[str] = field(default_factory=lambda: list(CATEGORICAL_FEATURES))
    medians: dict[str, float] = field(default_factory=dict)
    categories: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def fit(cls, matrix: pd.DataFrame) -> "FeatureEncoder":
        """matrix - результат prepare_features / model_matrix"""
        encoder = cls()
        numeric = encoder._numeric_block(matrix, impute=False)
        encoder.medians = {
            name: float(np.nanmedian(numeric[:, index]))
            for index, name in enumerate(encoder.numeric)
        }
        encoder.categories = {
            name: sorted(str(value) for value in matrix[name].dropna().unique())
            for name in encoder.categorical
        }
        return encoder

    @property
    def feature_names(self) -> list[str]:
        names = list(self.numeric)
        for column in self.categorical:
            names.extend(f"{column}={value}" for value in self.categories[column])
        return names

    @property
    def n_features(self) -> int:
        return len(self.feature_names)

    def _numeric_block(self, matrix: pd.DataFrame, impute: bool) -> np.ndarray:
        block = matrix[self.numeric].to_numpy(dtype=np.float64, na_value=np.nan)
        log_index = [self.numeric.index(name) for name in self.log_features]
        block[:, log_index] = signed_log1p(block[:, log_index])
        block[~np.isfinite(block)] = np.nan
        if impute:
            medians = np.array([self.medians[name] for name in self.numeric])
            rows, cols = np.where(np.isnan(block))
            block[rows, cols] = medians[cols]
        return block

    def transform(self, matrix: pd.DataFrame) -> np.ndarray:
        if not self.medians:
            raise RuntimeError("Энкодер не обучен: вызовите fit")
        blocks = [self._numeric_block(matrix, impute=True)]
        for column in self.categorical:
            values = matrix[column].astype(object).where(matrix[column].notna(), None)
            values = values.map(lambda item: None if item is None else str(item))
            levels = self.categories[column]
            onehot = np.zeros((len(matrix), len(levels)), dtype=np.float64)
            for index, level in enumerate(levels):
                onehot[:, index] = (values == level).to_numpy()
            blocks.append(onehot)
        return np.hstack(blocks).astype(np.float32)

    def encode_raw(self, raw: pd.DataFrame) -> np.ndarray:
        """Сырые колонки клиента -> вход нейросети (эталонный путь через pandas)"""
        from credit_scoring.data.features import prepare_features

        return self.transform(prepare_features(raw))

    def encode_records(self, records: Sequence[Mapping[str, float]]) -> np.ndarray:
        """Быстрый путь для сервиса: те же признаки, что в features.py, на numpy.

        На одной заявке pandas-путь тратит ~4 мс на накладные расходы, а сама
        модель считается за ~10 мкс. Здесь признаки собираются из массивов
        напрямую; эквивалентность с encode_raw проверяется в тестах.
        """
        if not self.medians:
            raise RuntimeError("Энкодер не обучен: вызовите fit")
        raw = {
            name: np.fromiter(
                (_to_float(record.get(name)) for record in records),
                dtype=np.float64,
                count=len(records),
            )
            for name in RAW_FEATURES
        }
        education = raw["EDUCATION"]
        raw["EDUCATION"] = np.where(np.isin(education, [1, 2, 3]), education, 4.0)
        raw["MARRIAGE"] = np.where(raw["MARRIAGE"] == 0, 3.0, raw["MARRIAGE"])

        pay = np.column_stack([raw[name] for name in PAY_STATUS_COLS])
        bills = np.column_stack([raw[name] for name in BILL_COLS])
        payments = np.column_stack([raw[name] for name in PAY_AMT_COLS])
        with np.errstate(divide="ignore", invalid="ignore"):
            limit = np.where(raw["LIMIT_BAL"] == 0, np.nan, raw["LIMIT_BAL"])
            utilization = raw["BILL_AMT1"] / limit
            previous_bill = np.clip(raw["BILL_AMT2"], 0, None)
            ratio = raw["PAY_AMT1"] / np.where(previous_bill > 0, previous_bill, np.nan)
        ratio[~np.isfinite(ratio)] = 0.0
        utilization[~np.isfinite(utilization)] = np.nan

        derived = {
            "pay_status_mean": pay.mean(axis=1),
            "pay_status_max": pay.max(axis=1),
            "n_late_payments": (pay > 0).sum(axis=1).astype(np.float64),
            "bill_amt_mean": bills.mean(axis=1),
            "bill_amt_std": np.nan_to_num(bills.std(axis=1)),
            "pay_amt_mean": payments.mean(axis=1),
            "utilization": utilization,
            "payment_ratio": ratio,
            "bill_trend": raw["BILL_AMT1"] - raw["BILL_AMT6"],
        }
        columns = {**raw, **derived}
        block = np.column_stack([columns[name] for name in self.numeric])
        log_index = [self.numeric.index(name) for name in self.log_features]
        block[:, log_index] = signed_log1p(block[:, log_index])
        block[~np.isfinite(block)] = np.nan
        medians = np.array([self.medians[name] for name in self.numeric])
        rows, cols = np.where(np.isnan(block))
        block[rows, cols] = medians[cols]

        age = raw["AGE"]
        bin_index = np.digitize(age, AGE_BINS, right=False) - 1
        valid_age = (age >= AGE_BINS[0]) & (age < AGE_BINS[-1])
        labels = np.array(AGE_LABELS, dtype=object)
        categorical = {
            "SEX": _codes(raw["SEX"]),
            "EDUCATION": _codes(raw["EDUCATION"]),
            "MARRIAGE": _codes(raw["MARRIAGE"]),
            "age_bin": np.where(
                valid_age, labels[np.clip(bin_index, 0, len(labels) - 1)], None
            ),
        }
        blocks = [block]
        for column in self.categorical:
            values = categorical[column]
            levels = self.categories[column]
            blocks.append(
                np.column_stack([values == level for level in levels]).astype(
                    np.float64
                )
            )
        return np.hstack(blocks).astype(np.float32)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, payload: dict) -> "FeatureEncoder":
        return cls(**payload)

    @classmethod
    def from_json(cls, payload: str) -> "FeatureEncoder":
        return cls.from_dict(json.loads(payload))
