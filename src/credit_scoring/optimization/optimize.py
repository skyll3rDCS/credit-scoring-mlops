"""Оптимизация модели: INT8-квантизация и структурный прунинг.

Варианты:
- int8_dynamic - веса INT8, активации квантуются на лету (quantize_dynamic);
- int8_static - QDQ-квантизация весов и активаций с калибровкой на train;
- pruned - L1-структурный прунинг нейронов скрытых слоев: слабые нейроны
  физически удаляются, сеть становится уже, после чего дообучается;
- pruned_int8 - прунинг и затем динамическая квантизация.

Для каждого варианта считаются размер файла, число параметров, ROC-AUC
на тесте, расхождение вероятностей с fp32 и доля совпадающих классов.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import mlflow
import numpy as np
import torch
from onnxruntime.quantization import (
    CalibrationDataReader,
    CalibrationMethod,
    QuantFormat,
    QuantType,
    quant_pre_process,
    quantize_dynamic,
    quantize_static,
)
from torch import nn

from credit_scoring.config import load_params, models_dir, reports_dir
from credit_scoring.models.encoder import FeatureEncoder
from credit_scoring.models.metrics import classification_metrics
from credit_scoring.models.network import (
    CreditScoringNet,
    load_checkpoint,
    predict_proba,
    save_checkpoint,
)
from credit_scoring.models.train import encoded_splits, fit_config, fit_network
from credit_scoring.optimization.export_onnx import build_metadata, export_to_onnx
from credit_scoring.optimization.onnx_utils import (
    INPUT_NAME,
    create_session,
    file_size_kb,
    read_metadata,
    run_session,
    write_metadata,
)
from credit_scoring.tracking import configure_tracking, training_run_id, write_json


class ArrayCalibrationReader(CalibrationDataReader):
    def __init__(self, features: np.ndarray, batch_size: int = 64):
        self._batches = iter(
            [
                {INPUT_NAME: features[start : start + batch_size]}
                for start in range(0, len(features), batch_size)
            ]
        )

    def get_next(self):
        return next(self._batches, None)


def _preprocessed(source: Path, workdir: Path) -> Path:
    target = workdir / f"{source.stem}_pre.onnx"
    quant_pre_process(str(source), str(target), skip_symbolic_shape=True)
    return target


def _base_version(path: Path) -> str:
    return read_metadata(path)["model_version"].split("+")[0]


def _copy_metadata(source: Path, target: Path, variant: str) -> None:
    metadata = read_metadata(source)
    metadata["variant"] = variant
    metadata["model_version"] = f"{_base_version(source)}+{variant}"
    write_metadata(target, metadata)


def quantize_int8_dynamic(source: Path, target: Path) -> Path:
    with tempfile.TemporaryDirectory() as workdir:
        prepared = _preprocessed(source, Path(workdir))
        quantize_dynamic(
            str(prepared),
            str(target),
            weight_type=QuantType.QInt8,
            per_channel=True,
        )
    return target


def quantize_int8_static(source: Path, target: Path, calibration: np.ndarray) -> Path:
    with tempfile.TemporaryDirectory() as workdir:
        prepared = _preprocessed(source, Path(workdir))
        quantize_static(
            str(prepared),
            str(target),
            ArrayCalibrationReader(calibration),
            quant_format=QuantFormat.QDQ,
            activation_type=QuantType.QUInt8,
            weight_type=QuantType.QInt8,
            per_channel=True,
            calibrate_method=CalibrationMethod.MinMax,
        )
    return target


def l1_structured_prune(net: CreditScoringNet, ratio: float) -> CreditScoringNet:
    """Удаляет долю ratio нейронов каждого скрытого слоя с наименьшей L1-нормой.

    Веса строки i слоя k - это входы нейрона i. Нейрон удаляется вместе со
    своей строкой в слое k и столбцом в слое k+1, поэтому получается плотная
    сеть меньшего размера, а не матрица с нулями.
    """
    keep_indices: list[torch.Tensor] = []
    for layer in net.hidden:
        n_keep = max(1, int(round(layer.out_features * (1 - ratio))))
        scores = layer.weight.detach().abs().sum(dim=1)
        keep_indices.append(torch.sort(torch.topk(scores, n_keep).indices).values)

    pruned = CreditScoringNet(
        n_features=net.n_features,
        hidden_sizes=[len(indices) for indices in keep_indices],
        dropout=net.dropout_rate,
    )
    pruned.mean.copy_(net.mean)
    pruned.std.copy_(net.std)
    previous = torch.arange(net.n_features)
    with torch.no_grad():
        for source, target, keep in zip(net.hidden, pruned.hidden, keep_indices):
            target.weight.copy_(source.weight[keep][:, previous])
            target.bias.copy_(source.bias[keep])
            previous = keep
        pruned.output.weight.copy_(net.output.weight[:, previous])
        pruned.output.bias.copy_(net.output.bias)
    return pruned


def _count_parameters(module: nn.Module) -> int:
    return sum(parameter.numel() for parameter in module.parameters())


def evaluate_variant(
    name: str,
    path: Path,
    features: np.ndarray,
    target: np.ndarray,
    reference: np.ndarray,
    threshold: float,
    n_parameters: int,
) -> dict:
    probabilities = run_session(create_session(path), features)
    metrics = classification_metrics(target, probabilities, threshold)
    return {
        "variant": name,
        "file": str(path.relative_to(models_dir().parent)),
        "size_kb": file_size_kb(path),
        "n_parameters": n_parameters,
        **metrics,
        "max_abs_diff_vs_fp32": float(np.abs(probabilities - reference).max()),
        "class_agreement_vs_fp32": float(
            np.mean((probabilities >= threshold) == (reference >= threshold))
        ),
    }


def run_optimization() -> dict:
    params = load_params()
    train_params = params["train"]
    opt_params = params["optimize"]
    threshold = float(train_params["threshold"])
    onnx_dir = models_dir() / "onnx"
    fp32_path = onnx_dir / "model.onnx"

    _, (x_train, y_train), (x_val, y_val), (x_test, y_test) = encoded_splits(
        train_params
    )
    rng = np.random.default_rng(int(train_params["random_state"]))
    calibration_rows = min(int(opt_params["calibration_rows"]), len(x_train))
    calibration = x_train[rng.choice(len(x_train), calibration_rows, replace=False)]

    net = load_checkpoint(models_dir() / "nn" / "model.pt")
    reference = run_session(create_session(fp32_path), x_test)

    paths = {
        "fp32": fp32_path,
        "int8_dynamic": onnx_dir / "model_int8_dynamic.onnx",
        "int8_static": onnx_dir / "model_int8_static.onnx",
        "pruned": onnx_dir / "model_pruned.onnx",
        "pruned_int8": onnx_dir / "model_pruned_int8.onnx",
    }
    quantize_int8_dynamic(fp32_path, paths["int8_dynamic"])
    _copy_metadata(fp32_path, paths["int8_dynamic"], "int8_dynamic")
    quantize_int8_static(fp32_path, paths["int8_static"], calibration)
    _copy_metadata(fp32_path, paths["int8_static"], "int8_static")

    ratio = float(opt_params["prune_ratio"])
    pruned = l1_structured_prune(net, ratio)
    pruned_before_finetune = classification_metrics(
        y_test, predict_proba(pruned, x_test), threshold
    )
    pruned, history = fit_network(
        pruned,
        x_train,
        y_train,
        x_val,
        y_val,
        fit_config(train_params, epochs=int(opt_params["finetune_epochs"])),
    )
    save_checkpoint(pruned, models_dir() / "nn" / "model_pruned.pt")
    encoder = FeatureEncoder.from_json(read_metadata(fp32_path)["encoder"])
    metadata = build_metadata(
        encoder, f"{_base_version(fp32_path)}+pruned", variant="pruned"
    )
    export_to_onnx(pruned, paths["pruned"], int(params["onnx"]["opset"]), metadata)
    quantize_int8_dynamic(paths["pruned"], paths["pruned_int8"])
    _copy_metadata(paths["pruned"], paths["pruned_int8"], "pruned_int8")

    n_params = {
        "fp32": _count_parameters(net),
        "int8_dynamic": _count_parameters(net),
        "int8_static": _count_parameters(net),
        "pruned": _count_parameters(pruned),
        "pruned_int8": _count_parameters(pruned),
    }
    variants = [
        evaluate_variant(
            name, path, x_test, y_test, reference, threshold, n_params[name]
        )
        for name, path in paths.items()
    ]
    base = variants[0]
    max_drop = float(opt_params["max_auc_drop"])
    for item in variants:
        item["auc_drop_vs_fp32"] = base["roc_auc"] - item["roc_auc"]
        item["size_ratio_vs_fp32"] = item["size_kb"] / base["size_kb"]
        item["accepted"] = item["auc_drop_vs_fp32"] <= max_drop

    report = {
        "max_auc_drop": max_drop,
        "prune_ratio": ratio,
        "pruned_hidden_sizes": pruned.hidden_sizes,
        "pruned_before_finetune": pruned_before_finetune,
        "finetune_epochs": len(history),
        "variants": variants,
    }
    write_json(reports_dir() / "optimization.json", report)
    _log_to_mlflow(train_params["experiment_name"], paths, variants)

    print(f"{'вариант':<14}{'KB':>9}{'params':>9}{'ROC-AUC':>9}{'dAUC':>9}{'agree':>8}")
    for item in variants:
        print(
            f"{item['variant']:<14}{item['size_kb']:>9.1f}{item['n_parameters']:>9}"
            f"{item['roc_auc']:>9.4f}{item['auc_drop_vs_fp32']:>9.4f}"
            f"{item['class_agreement_vs_fp32']:>8.4f}"
        )
    return report


def _log_to_mlflow(experiment: str, paths: dict[str, Path], variants: list[dict]):
    run_id = training_run_id()
    if not run_id:
        return
    configure_tracking(experiment)
    with mlflow.start_run(run_id=run_id):
        for item in variants:
            prefix = f"opt_{item['variant']}_"
            mlflow.log_metrics(
                {
                    prefix + "size_kb": item["size_kb"],
                    prefix + "roc_auc": item["roc_auc"],
                    prefix + "auc_drop": item["auc_drop_vs_fp32"],
                }
            )
        for path in paths.values():
            mlflow.log_artifact(str(path), artifact_path="onnx")
        mlflow.log_artifact(str(reports_dir() / "optimization.json"))


def main() -> None:
    run_optimization()


if __name__ == "__main__":
    main()
