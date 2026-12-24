import json
from pathlib import Path

import pandas as pd

from credit_scoring.retraining.quality_gate import evaluate_candidate

ROOT = Path(__file__).parents[1]


def test_current_model_passes_gate():
    params = {
        "min_roc_auc": 0.75,
        "max_auc_degradation": 0.005,
        "max_p95_latency_ms": 20.0,
    }
    test_df = pd.read_csv(ROOT / "data" / "processed" / "test.csv")
    validation = json.loads(
        (ROOT / "reports" / "onnx_validation.json").read_text(encoding="utf-8")
    )
    champion = {"version": "1", "roc_auc": 0.776}
    result = evaluate_candidate(
        ROOT / "models" / "onnx" / "model.onnx", test_df, params, champion, validation
    )
    failed = [item["check"] for item in result["checks"] if not item["passed"]]
    assert result["passed"], failed


def test_gate_rejects_weak_champion_gap():
    params = {
        "min_roc_auc": 0.99,
        "max_auc_degradation": 0.0,
        "max_p95_latency_ms": 20.0,
    }
    test_df = pd.read_csv(ROOT / "data" / "processed" / "test.csv")
    result = evaluate_candidate(
        ROOT / "models" / "onnx" / "model.onnx", test_df, params, None, None
    )
    assert not result["passed"]
    assert "min_roc_auc" in [
        item["check"] for item in result["checks"] if not item["passed"]
    ]
