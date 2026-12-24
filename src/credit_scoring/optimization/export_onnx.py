"""Конвертация PyTorch-модели в ONNX.

Вход графа - float32 [batch, n_features] после энкодера, выход - вероятность
дефолта [batch]. Нормализация признаков и сигмоида находятся внутри графа.
В metadata_props кладутся параметры энкодера и версия модели, поэтому
сервису для инференса достаточно одного .onnx-файла.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import torch

from credit_scoring.config import load_params, models_dir, reports_dir
from credit_scoring.models.encoder import FeatureEncoder
from credit_scoring.models.network import (
    CreditScoringNet,
    ProbabilityModel,
    load_checkpoint,
)
from credit_scoring.optimization.onnx_utils import (
    INPUT_NAME,
    OUTPUT_NAME,
    write_metadata,
)


def default_paths() -> dict[str, Path]:
    return {
        "checkpoint": models_dir() / "nn" / "model.pt",
        "encoder": models_dir() / "nn" / "encoder.json",
        "onnx": models_dir() / "onnx" / "model.onnx",
    }


def model_version(run_id: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"nn-{stamp}-{(run_id or 'local')[:8]}"


def export_to_onnx(
    net: CreditScoringNet,
    destination: Path,
    opset: int,
    metadata: dict[str, str] | None = None,
) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    model = ProbabilityModel(net).eval()
    example = torch.zeros(2, net.n_features, dtype=torch.float32)
    batch = torch.export.Dim("batch", min=1, max=1_000_000)
    program = torch.onnx.export(
        model,
        (example,),
        input_names=[INPUT_NAME],
        output_names=[OUTPUT_NAME],
        opset_version=opset,
        dynamo=True,
        dynamic_shapes={"features": {0: batch}},
        optimize=True,
        external_data=False,
    )
    program.save(str(destination), external_data=False)
    if metadata:
        write_metadata(destination, metadata)
    return destination


def build_metadata(encoder: FeatureEncoder, version: str, variant: str) -> dict:
    train_metrics_path = reports_dir() / "train_metrics.json"
    train_metrics = {}
    if train_metrics_path.exists():
        train_metrics = json.loads(train_metrics_path.read_text(encoding="utf-8"))
    return {
        "model_version": version,
        "variant": variant,
        "encoder": encoder.to_json(),
        "feature_names": json.dumps(encoder.feature_names),
        "threshold": str(load_params()["train"]["threshold"]),
        "train_test_roc_auc": str(
            train_metrics.get("test_metrics", {}).get("roc_auc", "")
        ),
        "mlflow_run_id": str(train_metrics.get("mlflow_run_id", "")),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def run_export(paths: dict[str, Path] | None = None) -> Path:
    paths = paths or default_paths()
    params = load_params()
    net = load_checkpoint(paths["checkpoint"])
    encoder = FeatureEncoder.from_json(paths["encoder"].read_text(encoding="utf-8"))
    train_metrics = json.loads(
        (reports_dir() / "train_metrics.json").read_text(encoding="utf-8")
    )
    version = model_version(train_metrics.get("mlflow_run_id"))
    export_to_onnx(
        net,
        paths["onnx"],
        opset=int(params["onnx"]["opset"]),
        metadata=build_metadata(encoder, version, variant="fp32"),
    )
    print(f"ONNX-модель {version}: {paths['onnx']}")
    return paths["onnx"]


def main() -> None:
    parser = argparse.ArgumentParser(description="PyTorch -> ONNX")
    parser.add_argument("--checkpoint", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    paths = default_paths()
    if args.checkpoint:
        paths["checkpoint"] = args.checkpoint
    if args.output:
        paths["onnx"] = args.output
    run_export(paths)


if __name__ == "__main__":
    main()
