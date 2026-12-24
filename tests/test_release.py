import pytest

from credit_scoring.retraining.release import build_dispatch


def result(**overrides) -> dict:
    base = {
        "gate_passed": True,
        "run_id": "20261213T150000Z",
        "model_version": "nn-20261213-abc",
        "candidate_roc_auc": 0.7812,
        "reasons": ["drift:concept_drift"],
        "artifacts_uri": "s3://reports/runs/20261213T150000Z",
        "registry": {"version": "4"},
    }
    return {**base, **overrides}


def test_dispatch_payload():
    body = build_dispatch(result())
    assert body["event_type"] == "retrain-release"
    payload = body["client_payload"]
    assert payload["run_id"] == "20261213T150000Z"
    assert payload["roc_auc"] == 0.7812
    assert payload["registry_version"] == "4"


def test_failed_gate_blocks_release():
    with pytest.raises(ValueError):
        build_dispatch(result(gate_passed=False))
