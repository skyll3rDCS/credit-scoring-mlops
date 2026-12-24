"""Стадия prepare: проверка схемы, признаки, разбиение на train и test"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from sklearn.model_selection import train_test_split

from credit_scoring.config import data_dir, load_params
from credit_scoring.data.features import (
    REQUIRED_RAW_COLUMNS,
    TARGET,
    add_features,
    normalize_demographics,
    standardize_columns,
)
from credit_scoring.data.load import ensure_raw_data


class SchemaError(ValueError):
    pass


def check_schema(frame: pd.DataFrame) -> None:
    """Минимальный контракт сырых данных перед обучением"""
    missing = [column for column in REQUIRED_RAW_COLUMNS if column not in frame]
    if missing:
        raise SchemaError(f"Нет колонок: {missing}")
    if frame[REQUIRED_RAW_COLUMNS].isna().any().any():
        raise SchemaError("В сырых данных есть пропуски")
    if not set(frame[TARGET].unique()) <= {0, 1}:
        raise SchemaError("Целевая метка должна быть 0 или 1")
    if (frame["LIMIT_BAL"] <= 0).any():
        raise SchemaError("LIMIT_BAL должен быть положительным")
    if not frame["AGE"].between(18, 100).all():
        raise SchemaError("AGE вне диапазона 18-100")


def prepare_dataset(
    raw: pd.DataFrame, test_size: float, random_state: int
) -> tuple[pd.DataFrame, pd.DataFrame]:
    standardized = standardize_columns(raw)
    check_schema(standardized)
    featured = add_features(normalize_demographics(standardized))
    train_df, test_df = train_test_split(
        featured,
        test_size=test_size,
        random_state=random_state,
        stratify=featured[TARGET],
    )
    return train_df.reset_index(drop=True), test_df.reset_index(drop=True)


def run_prepare() -> tuple[Path, Path]:
    params = load_params()["prepare"]
    raw = pd.read_csv(ensure_raw_data())
    train_df, test_df = prepare_dataset(
        raw,
        test_size=float(params["test_size"]),
        random_state=int(params["random_state"]),
    )
    processed = data_dir() / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    train_path = processed / "train.csv"
    test_path = processed / "test.csv"
    train_df.to_csv(train_path, index=False)
    test_df.to_csv(test_path, index=False)
    print(f"train: {train_df.shape} -> {train_path}")
    print(f"test: {test_df.shape} -> {test_path}")
    print(
        f"default rate train={train_df[TARGET].mean():.4f} "
        f"test={test_df[TARGET].mean():.4f}"
    )
    return train_path, test_path


def main() -> None:
    run_prepare()


if __name__ == "__main__":
    main()
