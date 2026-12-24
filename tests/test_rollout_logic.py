import json

import pytest

from credit_scoring.deploy.rollout import (
    StepMetrics,
    Thresholds,
    evaluate,
    plan_steps,
    set_routes,
)

THRESHOLDS = Thresholds()


def metrics(**overrides) -> StepMetrics:
    base = dict(requests=1000, error_rate=0.0, p95_ms=10.0, stable_error_rate=0.0)
    return StepMetrics(**{**base, **overrides})


def test_evaluate():
    assert evaluate(metrics(), THRESHOLDS).passed
    low = evaluate(metrics(requests=10), THRESHOLDS)
    assert not low.passed and "мало запросов" in low.reasons[0]
    errors = evaluate(metrics(error_rate=0.05), THRESHOLDS)
    assert not errors.passed
    worse = evaluate(metrics(error_rate=0.015, stable_error_rate=0.0), THRESHOLDS)
    assert not worse.passed
    slow = evaluate(metrics(p95_ms=80), THRESHOLDS)
    assert not slow.passed


def test_plan_steps():
    assert plan_steps("blue-green", [10, 50]) == [100]
    assert plan_steps("canary", [50, 10, 10]) == [10, 50, 100]
    with pytest.raises(ValueError):
        set_routes({"spec": {"http": []}}, 10, False)


def test_set_routes_weights_and_mirror():
    service = {
        "metadata": {"resourceVersion": "7"},
        "spec": {
            "http": [
                {
                    "name": "canary-header",
                    "route": [{"destination": {"subset": "canary"}, "weight": 100}],
                },
                {
                    "name": "primary",
                    "route": [
                        {
                            "destination": {"host": "api.svc", "subset": "stable"},
                            "weight": 100,
                        },
                        {
                            "destination": {"host": "api.svc", "subset": "canary"},
                            "weight": 0,
                        },
                    ],
                },
            ]
        },
    }
    set_routes(service, 25, mirror=True)
    primary = service["spec"]["http"][1]
    weights = {
        item["destination"]["subset"]: item["weight"] for item in primary["route"]
    }
    assert weights == {"stable": 75, "canary": 25}
    assert primary["mirror"] == {"host": "api.svc", "subset": "canary"}
    assert service["metadata"]["resourceVersion"] == "7"

    set_routes(service, 0, mirror=False)
    assert "mirror" not in service["spec"]["http"][1]
    assert json.dumps(service["spec"]["http"][1]).count("mirror") == 0
