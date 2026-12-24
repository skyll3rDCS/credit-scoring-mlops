"""Общие функции для работы с ONNX-моделями"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import onnxruntime as ort

INPUT_NAME = "features"
OUTPUT_NAME = "probability"

ort.disable_telemetry_events()


def write_metadata(path: Path, metadata: dict[str, str]) -> None:
    """Дописывает metadata_props: энкодер, версия модели, метрики"""
    import onnx

    model = onnx.load(str(path))
    existing = {prop.key: prop for prop in model.metadata_props}
    for key, value in metadata.items():
        if key in existing:
            existing[key].value = str(value)
        else:
            prop = model.metadata_props.add()
            prop.key = key
            prop.value = str(value)
    onnx.save(model, str(path))


def read_metadata(path: Path) -> dict[str, str]:
    import onnx

    model = onnx.load(str(path), load_external_data=False)
    return {prop.key: prop.value for prop in model.metadata_props}


def session_metadata(session: ort.InferenceSession) -> dict[str, str]:
    """Метаданные через onnxruntime: образу API не нужен пакет onnx"""
    return dict(session.get_modelmeta().custom_metadata_map)


def session_options(threads: int | None = None) -> ort.SessionOptions:
    options = ort.SessionOptions()
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.log_severity_level = 3
    threads = threads or int(os.environ.get("ORT_INTRA_OP_THREADS", "0"))
    if threads:
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
    return options


def create_session(
    path: Path,
    threads: int | None = None,
    providers: list[str] | None = None,
) -> ort.InferenceSession:
    return ort.InferenceSession(
        str(path),
        sess_options=session_options(threads),
        providers=providers or ["CPUExecutionProvider"],
    )


def run_session(session: ort.InferenceSession, features: np.ndarray) -> np.ndarray:
    output = session.run(
        [OUTPUT_NAME], {INPUT_NAME: np.ascontiguousarray(features, dtype=np.float32)}
    )[0]
    return np.asarray(output, dtype=np.float32).reshape(-1)


def file_size_kb(path: Path) -> float:
    return round(path.stat().st_size / 1024, 2)


def metadata_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)
