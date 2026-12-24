import fakeredis
import pytest

from credit_scoring.serving.cache import PredictionCache


def test_roundtrip_and_ttl():
    cache = PredictionCache(fakeredis.FakeRedis(), ttl_seconds=60)
    assert cache.get("missing") is None
    cache.set("client-1:v1", 0.42)
    assert cache.get("client-1:v1") == pytest.approx(0.42)
    assert cache.ping()


def test_unavailable_redis_does_not_break_serving():
    cache = PredictionCache(fakeredis.FakeRedis(), ttl_seconds=60)
    cache.client = BrokenClient()
    assert cache.get("key") is None
    cache.set("key", 0.5)  # не бросает
    assert cache.ping() is False


class BrokenClient:
    def get(self, key):
        raise ConnectionError("redis down")

    def set(self, key, value, ex=None):
        raise ConnectionError("redis down")

    def ping(self):
        raise ConnectionError("redis down")
