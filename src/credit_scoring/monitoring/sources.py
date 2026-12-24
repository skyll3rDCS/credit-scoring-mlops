"""Источники данных для мониторинга: эталон, CSV и журнал предсказаний в Loki"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

from credit_scoring.config import data_dir
from credit_scoring.data.features import RAW_FEATURES, TARGET

LOKI_QUERY = '{app="credit-scoring-api"} | json | event="prediction"'


def load_reference() -> pd.DataFrame:
    """Обучающая выборка: эталон распределений признаков"""
    frame = pd.read_csv(data_dir() / "processed" / "train.csv")
    return frame[RAW_FEATURES + [TARGET]]


def load_current_csv(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    missing = [column for column in RAW_FEATURES if column not in frame.columns]
    if missing:
        raise KeyError(f"В {path} нет колонок: {missing}")
    keep = RAW_FEATURES + [
        c for c in (TARGET, "request_id", "probability") if c in frame
    ]
    return frame[keep]


def _loki_request(base_url: str, params: dict) -> dict:
    url = (
        base_url.rstrip("/")
        + "/loki/api/v1/query_range?"
        + urllib.parse.urlencode(params)
    )
    with urllib.request.urlopen(url, timeout=60) as response:  # nosec B310
        return json.loads(response.read().decode("utf-8"))


def load_current_from_loki(
    base_url: str,
    since_hours: float = 24.0,
    limit: int = 5000,
    query: str = LOKI_QUERY,
) -> pd.DataFrame:
    """Признаки и вероятности из событий "prediction", которые пишет API"""
    end_ns = time.time_ns()
    start_ns = end_ns - int(since_hours * 3600 * 1e9)
    payload = _loki_request(
        base_url,
        {
            "query": query,
            "start": str(start_ns),
            "end": str(end_ns),
            "limit": str(limit),
            "direction": "backward",
        },
    )
    rows = []
    for stream in payload.get("data", {}).get("result", []):
        for _, line in stream.get("values", []):
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            features = event.get("features")
            if not features:
                continue
            rows.append(
                {
                    **{name: features.get(name) for name in RAW_FEATURES},
                    "request_id": event.get("request_id"),
                    "probability": event.get("probability"),
                    "variant": event.get("variant"),
                    "model_version": event.get("model_version"),
                }
            )
    if not rows:
        raise ValueError(
            f"В Loki нет событий prediction с признаками за {since_hours} ч"
        )
    return pd.DataFrame(rows)


def attach_labels(current: pd.DataFrame, labels_path: Path | None) -> pd.DataFrame:
    """Фактические исходы приходят позже: join по request_id"""
    if labels_path is None or TARGET in current.columns:
        return current
    labels = pd.read_csv(labels_path)[["request_id", TARGET]]
    return current.merge(labels, on="request_id", how="left")
