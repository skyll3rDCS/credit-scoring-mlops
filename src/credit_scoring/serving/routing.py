"""A/B-маршрутизация запросов между версиями модели"""

from __future__ import annotations

import hashlib
import random


class ABRouter:
    """Доля share_b запросов уходит в вариант B.

    При известном client_id вариант выбирается по хешу, поэтому один клиент
    всегда попадает в одну группу: это нужно, чтобы сравнивать версии на
    непересекающихся аудиториях. Без client_id выбор случайный.
    """

    def __init__(
        self, share_b: float, salt: str = "credit-ab", seed: int | None = None
    ):
        if not 0.0 <= share_b <= 1.0:
            raise ValueError("share_b должен быть в диапазоне [0, 1]")
        self.share_b = share_b
        self.salt = salt
        self._random = random.Random(seed)  # nosec B311 - не криптография

    def bucket(self, client_id: str) -> float:
        digest = hashlib.sha256(f"{self.salt}:{client_id}".encode()).digest()
        return int.from_bytes(digest[:8], "big") / 2**64

    def choose(self, client_id: str | None = None) -> str:
        if self.share_b <= 0.0:
            return "A"
        if self.share_b >= 1.0:
            return "B"
        point = self.bucket(client_id) if client_id else self._random.random()
        return "B" if point < self.share_b else "A"
