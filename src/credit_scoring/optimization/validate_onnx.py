"""Проверка корректности конвертации PyTorch -> ONNX.

Проверки:
1. onnx.checker с full_check и вывод форм;
2. контракт графа: имя и тип входа, динамический batch, форма выхода;
3. метаданные: версия модели и энкодер, который восстанавливается из JSON;
4. численное совпадение с PyTorch на всем тесте (allclose по atol/rtol);
5. совпадение классов при рабочем пороге и равенство ROC-AUC;
6. граничные случаи: batch из 1 строки, нули, экстремальные значения.

Код возврата 1, если хотя бы одна проверка не прошла, поэтому скрипт
подходит для CI и стадии DVC.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import onnx

from credit_scoring.config import load_params, models_dir, reports_dir
from credit_scoring.data.features import TARGET, model_matrix
from credit_scoring.models.encoder import FeatureEncoder
from credit_scoring.models.metrics import classification_metrics
from credit_scoring.models.network import load_checkpoint, predict_proba
from credit_scoring.models.train import load_split
from credit_scoring.optimization.onnx_utils import (
    INPUT_NAME,
    OUTPUT_NAME,
    create_session,
    read_metadata,
    run_session,
)
from credit_scoring.tracking import write_json


def _check(results: list[dict], name: str, passed: bool, detail: str = "") -> None:
    results.append({"check": name, "passed": bool(passed), "detail": detail})


def validate_conversion(
    onnx_path: Path,
    checkpoint_path: Path,
    atol: float,
    rtol: float = 1e-4,
    threshold: float = 0.5,
) -> dict:
    results: list[dict] = []
    model = onnx.load(str(onnx_path))
    try:
        onnx.checker.check_model(model, full_check=True)
        onnx.shape_inference.infer_shapes(model, strict_mode=True)
        _check(results, "onnx_checker", True, f"opset={model.opset_import[0].version}")
    except Exception as exc:  # pragma: no cover - диагностика в отчете
        _check(results, "onnx_checker", False, str(exc))

    graph_inputs = {item.name: item for item in model.graph.input}
    graph_outputs = [item.name for item in model.graph.output]
    _check(results, "input_name", INPUT_NAME in graph_inputs, str(list(graph_inputs)))
    _check(results, "output_name", graph_outputs == [OUTPUT_NAME], str(graph_outputs))
    if INPUT_NAME in graph_inputs:
        tensor_type = graph_inputs[INPUT_NAME].type.tensor_type
        dims = tensor_type.shape.dim
        _check(
            results,
            "input_float32",
            tensor_type.elem_type == onnx.TensorProto.FLOAT,
            onnx.TensorProto.DataType.Name(tensor_type.elem_type),
        )
        _check(
            results,
            "dynamic_batch",
            bool(dims) and dims[0].dim_param != "" and dims[0].dim_value == 0,
            f"dim0={dims[0].dim_param or dims[0].dim_value}" if dims else "no dims",
        )

    metadata = read_metadata(onnx_path)
    encoder = None
    try:
        encoder = FeatureEncoder.from_json(metadata["encoder"])
        _check(
            results,
            "metadata",
            bool(metadata.get("model_version")),
            f"model_version={metadata.get('model_version')}, "
            f"n_features={encoder.n_features}",
        )
    except (KeyError, ValueError, TypeError) as exc:
        _check(results, "metadata", False, f"нет энкодера в метаданных: {exc}")

    session = create_session(onnx_path)
    net = load_checkpoint(checkpoint_path)
    _, test_df = load_split()
    if encoder is None:
        encoder = FeatureEncoder.from_json(
            (models_dir() / "nn" / "encoder.json").read_text(encoding="utf-8")
        )
    features = encoder.transform(model_matrix(test_df))
    target = test_df[TARGET].to_numpy(int)

    torch_prob = predict_proba(net, features)
    onnx_prob = run_session(session, features)
    abs_diff = np.abs(torch_prob - onnx_prob)
    _check(
        results,
        "numerical_allclose",
        np.allclose(torch_prob, onnx_prob, atol=atol, rtol=rtol),
        f"max_abs_diff={abs_diff.max():.2e}, mean_abs_diff={abs_diff.mean():.2e}",
    )
    agreement = float(np.mean((torch_prob >= threshold) == (onnx_prob >= threshold)))
    _check(results, "class_agreement", agreement == 1.0, f"agreement={agreement:.6f}")
    torch_metrics = classification_metrics(target, torch_prob, threshold)
    onnx_metrics = classification_metrics(target, onnx_prob, threshold)
    auc_diff = abs(torch_metrics["roc_auc"] - onnx_metrics["roc_auc"])
    _check(results, "roc_auc_equal", auc_diff < 1e-5, f"|delta|={auc_diff:.2e}")

    edge_cases = {
        "single_row": features[:1],
        "zeros": np.zeros((3, features.shape[1]), dtype=np.float32),
        "extreme": np.vstack(
            [features.min(axis=0) * 10, features.max(axis=0) * 10]
        ).astype(np.float32),
        "odd_batch": features[:7],
    }
    for name, batch in edge_cases.items():
        expected = predict_proba(net, batch)
        actual = run_session(session, batch)
        finite = bool(np.isfinite(actual).all())
        in_range = bool(((actual >= 0) & (actual <= 1)).all())
        close = np.allclose(expected, actual, atol=atol * 10, rtol=rtol)
        _check(
            results,
            f"edge_{name}",
            finite and in_range and close and actual.shape == (len(batch),),
            f"shape={actual.shape}, max_abs_diff={np.abs(expected - actual).max():.2e}",
        )

    report = {
        "onnx_path": str(onnx_path),
        "checkpoint_path": str(checkpoint_path),
        "rows_compared": int(len(features)),
        "atol": atol,
        "rtol": rtol,
        "max_abs_diff": float(abs_diff.max()),
        "mean_abs_diff": float(abs_diff.mean()),
        "class_agreement": agreement,
        "pytorch_metrics": torch_metrics,
        "onnx_metrics": onnx_metrics,
        "checks": results,
        "passed": all(item["passed"] for item in results),
    }
    return report


def main() -> None:
    params = load_params()
    parser = argparse.ArgumentParser(description="Валидация ONNX против PyTorch")
    parser.add_argument(
        "--onnx", type=Path, default=models_dir() / "onnx" / "model.onnx"
    )
    parser.add_argument(
        "--checkpoint", type=Path, default=models_dir() / "nn" / "model.pt"
    )
    parser.add_argument("--atol", type=float, default=float(params["onnx"]["atol"]))
    parser.add_argument(
        "--report", type=Path, default=reports_dir() / "onnx_validation.json"
    )
    args = parser.parse_args()
    report = validate_conversion(
        args.onnx,
        args.checkpoint,
        atol=args.atol,
        threshold=float(params["train"]["threshold"]),
    )
    write_json(args.report, report)
    for item in report["checks"]:
        mark = "OK  " if item["passed"] else "FAIL"
        print(f"[{mark}] {item['check']}: {item['detail']}")
    print(f"Отчет: {args.report}")
    if not report["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
