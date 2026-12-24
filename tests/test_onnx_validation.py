"""ONNX-экспорт совпадает с PyTorch и не теряет качество после оптимизации."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
import pandas as pd
import pytest

from credit_scoring.data.features import RAW_FEATURES
from credit_scoring.models.encoder import FeatureEncoder
from credit_scoring.models.network import load_checkpoint, predict_proba
from credit_scoring.optimization.onnx_utils import read_metadata

ROOT = Path(__file__).parents[1]
ONNX_DIR = ROOT / "models" / "onnx"


@pytest.fixture(scope="module")
def reference():
    encoder = FeatureEncoder.from_json(
        (ROOT / "models" / "nn" / "encoder.json").read_text(encoding="utf-8")
    )
    net = load_checkpoint(ROOT / "models" / "nn" / "model.pt")
    frame = pd.read_csv(ROOT / "data" / "processed" / "test.csv")
    from credit_scoring.data.features import prepare_features

    features = encoder.transform(prepare_features(frame[RAW_FEATURES]))
    return features, predict_proba(net, features)


def _onnx_proba(path: Path, features: np.ndarray) -> np.ndarray:
    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    output = session.run(None, {"features": features.astype(np.float32)})[0]
    return output.reshape(-1)


def test_onnx_matches_pytorch(reference):
    features, expected = reference
    actual = _onnx_proba(ONNX_DIR / "model.onnx", features)
    assert np.max(np.abs(actual - expected)) < 1e-5


def test_optimized_variants_keep_quality():
    report = json.loads(
        (ROOT / "reports" / "optimization.json").read_text(encoding="utf-8")
    )
    baseline = next(item for item in report["variants"] if item["variant"] == "fp32")
    for item in report["variants"]:
        assert item["roc_auc"] >= baseline["roc_auc"] - 0.01, item["variant"]
    pruned = next(
        item for item in report["variants"] if item["variant"] == "pruned_int8"
    )
    assert pruned["size_kb"] < baseline["size_kb"] / 2


def test_metadata_present():
    metadata = read_metadata(ONNX_DIR / "model.onnx")
    assert metadata["model_version"].startswith("nn-")
    assert "variant" in metadata
