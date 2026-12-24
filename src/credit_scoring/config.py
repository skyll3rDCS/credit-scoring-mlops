"""Пути проекта и чтение params.yaml"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml


def project_root() -> Path:
    override = os.environ.get("PROJECT_ROOT")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2]


@lru_cache(maxsize=1)
def load_params() -> dict:
    path = project_root() / "params.yaml"
    with path.open(encoding="utf-8") as handle:
        params = yaml.safe_load(handle)
    if not isinstance(params, dict):
        raise ValueError(f"Некорректный файл параметров: {path}")
    return params


def data_dir() -> Path:
    return project_root() / "data"


def models_dir() -> Path:
    return project_root() / "models"


def reports_dir() -> Path:
    return project_root() / "reports"
