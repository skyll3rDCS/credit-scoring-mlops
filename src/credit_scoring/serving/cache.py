"""Кеш предсказаний в Redis.

Ключ - хеш канонического JSON признаков и версии модели, поэтому после
выкатки новой модели старые значения не используются. Ошибки Redis не
ломают запрос: сервис считает предсказание сам и отмечает ошибку в метриках.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping

from credit_scoring.serving import metrics

logger = logging.getLogger(__name__)


def cache_key(features: Mapping[str, float], model_version: str, variant: str) -> str:
    payload = json.dumps(features, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode()).hexdigest()
    return f"credit:pred:{model_version}:{variant}:{digest}"


class PredictionCache:
    def __init__(self, client=None, ttl_seconds: int = 3600):
        self.client = client
        self.ttl_seconds = ttl_seconds

    @classmethod
    def from_url(cls, url: str | None, ttl_seconds: int) -> "PredictionCache":
        if not url:
            return cls(None, ttl_seconds)
        import redis

        client = redis.Redis.from_url(
            url,
            socket_timeout=0.05,
            socket_connect_timeout=0.2,
            health_check_interval=30,
        )
        return cls(client, ttl_seconds)

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def get(self, key: str) -> float | None:
        if not self.enabled:
            return None
        try:
            value = self.client.get(key)
        except Exception as exc:  # noqa: BLE001 - кеш не должен ронять запрос
            metrics.CACHE_REQUESTS.labels(result="error").inc()
            logger.warning("redis get failed", extra={"error": str(exc)})
            return None
        metrics.CACHE_REQUESTS.labels(
            result="hit" if value is not None else "miss"
        ).inc()
        return float(value) if value is not None else None

    def set(self, key: str, probability: float) -> None:
        if not self.enabled:
            return
        try:
            self.client.set(key, f"{probability:.10f}", ex=self.ttl_seconds)
        except Exception as exc:  # noqa: BLE001
            metrics.CACHE_REQUESTS.labels(result="error").inc()
            logger.warning("redis set failed", extra={"error": str(exc)})

    def ping(self) -> bool:
        if not self.enabled:
            return False
        try:
            return bool(self.client.ping())
        except Exception:  # noqa: BLE001
            return False
