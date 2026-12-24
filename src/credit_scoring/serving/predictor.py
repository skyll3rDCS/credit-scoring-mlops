"""Загрузка ONNX-модели и расчет вероятности дефолта по сырым признакам"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import onnxruntime as ort

from credit_scoring.models.encoder import FeatureEncoder
from credit_scoring.optimization.onnx_utils import (
    create_session,
    run_session,
    session_metadata,
)


@dataclass
class OnnxModel:
    path: Path
    session: ort.InferenceSession
    encoder: FeatureEncoder
    model_version: str
    variant: str
    threshold: float

    @classmethod
    def load(cls, path: Path, threshold: float | None = None) -> "OnnxModel":
        if not path.exists():
            raise FileNotFoundError(f"Модель не найдена: {path}")
        session = create_session(path)
        metadata = session_metadata(session)
        if "encoder" not in metadata:
            raise ValueError(f"В {path} нет метаданных энкодера")
        return cls(
            path=path,
            session=session,
            encoder=FeatureEncoder.from_json(metadata["encoder"]),
            model_version=metadata.get("model_version", "unknown"),
            variant=metadata.get("variant", path.stem),
            threshold=(
                threshold
                if threshold is not None
                else float(metadata.get("threshold", 0.5))
            ),
        )

    def predict_proba(self, records: Sequence[Mapping[str, float]]) -> np.ndarray:
        return run_session(self.session, self.encoder.encode_records(records))

    def info(self) -> dict:
        return {
            "model_version": self.model_version,
            "variant": self.variant,
            "file": self.path.name,
            "threshold": self.threshold,
            "n_features": self.encoder.n_features,
        }
