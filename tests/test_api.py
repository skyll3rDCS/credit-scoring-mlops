import csv
from pathlib import Path

import fakeredis
import pytest
from fastapi.testclient import TestClient

from credit_scoring.serving.app import create_app
from credit_scoring.serving.cache import PredictionCache
from credit_scoring.serving.settings import Settings

MODELS = Path(__file__).parents[1] / "models" / "onnx"
SAMPLE = Path(__file__).parent / "fixtures" / "credit_sample.csv"


@pytest.fixture(scope="module")
def records() -> list[dict]:
    with SAMPLE.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [
        {
            name: float(value)
            for name, value in row.items()
            if name not in ("default.payment.next.month", "ID")
        }
        for row in rows
    ]


@pytest.fixture(scope="module")
def client(records):
    settings = Settings(
        model_a_path=MODELS / "model.onnx",
        model_b_path=MODELS / "model_pruned_int8.onnx",
        ab_traffic_share_b=0.5,
        shadow_model_path=MODELS / "model_int8_static.onnx",
    )
    app = create_app(
        settings, cache=PredictionCache(fakeredis.FakeRedis(), ttl_seconds=60)
    )
    with TestClient(app) as test_client:
        yield test_client


def test_health_ready_model(client):
    assert client.get("/health").json()["status"] == "ok"
    ready = client.get("/ready").json()
    assert ready["model_loaded"] and ready["cache_available"]
    info = client.get("/model").json()
    assert set(info["models"]) == {"A", "B", "shadow"}


def test_predict_contract_and_cache(client, records):
    payload = {**records[0], "client_id": "cache-me"}
    first = client.post("/predict", json=payload).json()
    second = client.post("/predict", json=payload).json()
    assert 0.0 <= first["probability"] <= 1.0
    assert first["prediction"] == int(first["probability"] >= 0.5)
    assert first["variant"] == second["variant"]
    assert second["cached"] is True
    assert first["probability"] == pytest.approx(second["probability"])


def test_forced_variant_and_batch(client, records):
    forced = client.post(
        "/predict", json=records[0], headers={"x-model-variant": "B"}
    ).json()
    assert forced["variant"] == "B"
    assert (
        client.post(
            "/predict", json=records[0], headers={"x-model-variant": "C"}
        ).status_code
        == 400
    )
    batch = client.post("/predict/batch", json={"records": records[:5]}).json()
    assert len(batch["predictions"]) == 5
    assert client.post("/predict", json={"LIMIT_BAL": 1}).status_code == 422


def test_risk_ordering(client, records):
    safe = client.post("/predict", json={**records[0], "PAY_0": -1, "PAY_2": -1}).json()
    risky = client.post(
        "/predict", json={**records[0], "PAY_0": 3, "PAY_2": 3, "PAY_3": 2}
    ).json()
    assert risky["probability"] > safe["probability"]


def test_metrics_exposed(client, records):
    client.post("/predict", json=records[0])
    body = client.get("/metrics").text
    assert "credit_model_predictions_total" in body
    assert "credit_shadow_predictions_total" in body
