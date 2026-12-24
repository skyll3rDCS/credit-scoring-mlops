from credit_scoring.retraining.triggers import decide_retraining, pending_batches

PARAMS = {"min_new_labeled_rows": 5000, "max_days_without_training": 30}


def test_no_reason_means_no_retrain():
    decision = decide_retraining(None, 100, 5, PARAMS)
    assert decision["retrain"] is False
    assert decision["reasons"] == []


def test_drift_performance_and_schedule():
    drift = {
        "retraining_recommended": True,
        "status": "concept_drift",
        "performance": {"decay_detected": True},
    }
    decision = decide_retraining(drift, 6000, 45, PARAMS)
    assert decision["retrain"]
    assert set(decision["reasons"]) == {
        "drift:concept_drift",
        "performance",
        "new_data",
        "schedule",
    }


def test_force_overrides_everything():
    decision = decide_retraining(None, 0, None, PARAMS, force=True)
    assert decision["reasons"] == ["manual"]


def test_pending_batches_skip_used():
    manifest = {
        "batches": [
            {"uri": "s3://b/a.csv", "rows": 3000},
            {"uri": "s3://b/b.csv", "rows": 4000},
        ]
    }
    pending = pending_batches(manifest, ["s3://b/a.csv"])
    assert pending == [{"uri": "s3://b/b.csv", "rows": 4000}]
