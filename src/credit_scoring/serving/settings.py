"""Конфигурация сервиса из переменных окружения (ConfigMap / Secret в Kubernetes)"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from credit_scoring.config import models_dir


def _optional_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else None


def _float(name: str, default: float) -> float:
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


@dataclass(frozen=True)
class Settings:
    model_a_path: Path
    model_b_path: Path | None = None
    ab_traffic_share_b: float = 0.0
    shadow_model_path: Path | None = None
    redis_url: str | None = None
    cache_ttl_seconds: int = 3600
    prediction_log_sample_rate: float = 1.0
    threshold: float | None = None
    app_version: str = "dev"
    deployment_track: str = "stable"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        model_a = _optional_path("MODEL_A_PATH") or _optional_path("MODEL_PATH")
        threshold = os.environ.get("DECISION_THRESHOLD", "").strip()
        share = _float("AB_TRAFFIC_SHARE_B", 0.0)
        if not 0.0 <= share <= 1.0:
            raise ValueError("AB_TRAFFIC_SHARE_B должен быть в диапазоне [0, 1]")
        return cls(
            model_a_path=model_a or models_dir() / "onnx" / "model.onnx",
            model_b_path=_optional_path("MODEL_B_PATH"),
            ab_traffic_share_b=share,
            shadow_model_path=_optional_path("SHADOW_MODEL_PATH"),
            redis_url=os.environ.get("REDIS_URL", "").strip() or None,
            cache_ttl_seconds=int(_float("CACHE_TTL_SECONDS", 3600)),
            prediction_log_sample_rate=_float("PREDICTION_LOG_SAMPLE_RATE", 1.0),
            threshold=float(threshold) if threshold else None,
            app_version=os.environ.get("APP_VERSION", "dev"),
            deployment_track=os.environ.get("DEPLOYMENT_TRACK", "stable"),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        )
