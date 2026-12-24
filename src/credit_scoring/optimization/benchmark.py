"""Бенчмарк инференса: PyTorch против ONNX Runtime и оптимизированных вариантов.

Сетка: вариант модели x исполнитель (CPU / CUDA / CoreML) x число потоков x
размер батча. Число потоков эмулирует инстансы с 1, 2 и 4 vCPU. Отдельно
меряется стоимость подготовки признаков (pandas + энкодер), потому что в
сервисе она идет перед каждым вызовом модели.

Результаты пишутся в reports/benchmark/results_<label>.json. Метка задается
переменной BENCHMARK_INSTANCE_LABEL: так одна и та же джоба, запущенная в
Kubernetes на CPU- и GPU-нодах, дает файлы, которые потом сводятся в один отчет.
"""

from __future__ import annotations

import argparse
import os
import platform
import subprocess  # nosec B404
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np
import onnxruntime as ort
import pandas as pd
import torch

from credit_scoring.config import load_params, models_dir, reports_dir
from credit_scoring.data.features import RAW_FEATURES, model_matrix
from credit_scoring.models.encoder import FeatureEncoder
from credit_scoring.models.network import load_checkpoint
from credit_scoring.models.train import load_split
from credit_scoring.optimization.onnx_utils import (
    INPUT_NAME,
    OUTPUT_NAME,
    file_size_kb,
    read_metadata,
    session_options,
)
from credit_scoring.tracking import write_json

ONNX_VARIANTS = {
    "onnx_fp32": "model.onnx",
    "onnx_int8_dynamic": "model_int8_dynamic.onnx",
    "onnx_int8_static": "model_int8_static.onnx",
    "onnx_pruned": "model_pruned.onnx",
    "onnx_pruned_int8": "model_pruned_int8.onnx",
}
TORCH_VARIANTS = {"pytorch_fp32": "model.pt", "pytorch_pruned": "model_pruned.pt"}


def cpu_model() -> str:
    try:
        if platform.system() == "Darwin":
            return subprocess.run(  # nosec B603 B607
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return platform.processor() or "unknown"


def gpu_model() -> str | None:
    if torch.cuda.is_available():
        return torch.cuda.get_device_name(0)
    return None


def system_info(label: str) -> dict:
    return {
        "label": label,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "cpu": cpu_model(),
        "logical_cpus": os.cpu_count(),
        "cpu_limit": _cgroup_cpu_limit(),
        "gpu": gpu_model(),
        "python": platform.python_version(),
        "torch": torch.__version__,
        "onnxruntime": ort.__version__,
        "ort_providers": ort.get_available_providers(),
    }


def _cgroup_cpu_limit() -> float | None:
    """Лимит CPU контейнера (cgroup v2), если бенчмарк идет в поде"""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        return None if quota == "max" else round(int(quota) / int(period), 2)
    except (OSError, ValueError):
        return None


def measure(
    fn: Callable[[], object], warmup: int, min_iterations: int, min_seconds: float
) -> dict:
    for _ in range(warmup):
        fn()
    timings: list[float] = []
    started = time.perf_counter()
    while len(timings) < min_iterations or time.perf_counter() - started < min_seconds:
        tick = time.perf_counter_ns()
        fn()
        timings.append((time.perf_counter_ns() - tick) / 1e6)
        if len(timings) >= 50_000:
            break
    values = np.asarray(timings)
    return {
        "iterations": int(values.size),
        "mean_ms": float(values.mean()),
        "p50_ms": float(np.percentile(values, 50)),
        "p95_ms": float(np.percentile(values, 95)),
        "p99_ms": float(np.percentile(values, 99)),
    }


PROVIDER_OPTIONS = {
    "CoreMLExecutionProvider": {
        "ModelFormat": "MLProgram",
        "MLComputeUnits": "CPUAndGPU",
    },
}


def _ort_runner(path: Path, threads: int, provider: str, batch: np.ndarray):
    options = session_options(threads)
    providers: list = ["CPUExecutionProvider"]
    if provider != "CPUExecutionProvider":
        providers.insert(0, (provider, PROVIDER_OPTIONS.get(provider, {})))
    session = ort.InferenceSession(str(path), sess_options=options, providers=providers)
    feed = {INPUT_NAME: batch}
    return lambda: session.run([OUTPUT_NAME], feed)


def _torch_runner(path: Path, threads: int, device: str, batch: np.ndarray):
    torch.set_num_threads(threads)
    net = load_checkpoint(path).to(device)
    tensor = torch.tensor(batch).to(device)

    def run():
        with torch.inference_mode():
            result = net(tensor)
            if device == "cuda":
                torch.cuda.synchronize()
            return result

    return run


def run_benchmark(
    label: str, quick: bool = False, threads: list[int] | None = None
) -> dict:
    params = load_params()["benchmark"]
    batch_sizes = [int(item) for item in params["batch_sizes"]]
    threads_grid = threads or [int(item) for item in params["threads"]]
    warmup = int(params["warmup"])
    min_iterations = int(params["min_iterations"])
    min_seconds = float(params["min_seconds"])
    if quick:
        batch_sizes, threads_grid, min_seconds = [1, 256], [1], 0.2

    onnx_dir = models_dir() / "onnx"
    nn_dir = models_dir() / "nn"
    encoder = FeatureEncoder.from_json(
        read_metadata(onnx_dir / "model.onnx")["encoder"]
    )
    _, test_df = load_split()
    features = encoder.transform(model_matrix(test_df))
    rng = np.random.default_rng(42)

    def batch_of(size: int) -> np.ndarray:
        rows = rng.choice(len(features), size=size, replace=size > len(features))
        return np.ascontiguousarray(features[rows], dtype=np.float32)

    available = ort.get_available_providers()
    accelerators = [
        name
        for name in ("CUDAExecutionProvider", "CoreMLExecutionProvider")
        if name in available
    ]
    records: list[dict] = []

    def record(variant, engine, device, threads, size, stats, size_kb):
        records.append(
            {
                "variant": variant,
                "engine": engine,
                "device": device,
                "threads": threads,
                "batch_size": size,
                "model_size_kb": size_kb,
                "throughput_rows_s": size / (stats["mean_ms"] / 1000),
                **stats,
            }
        )
        print(
            f"{variant:<18} {device:<7} t={threads} b={size:<5} "
            f"p50={stats['p50_ms']:.4f}ms p95={stats['p95_ms']:.4f}ms "
            f"rows/s={size / (stats['mean_ms'] / 1000):,.0f}"
        )

    for size in batch_sizes:
        batch = batch_of(size)
        for threads in threads_grid:
            for variant, filename in TORCH_VARIANTS.items():
                path = nn_dir / filename
                if not path.exists():
                    continue
                stats = measure(
                    _torch_runner(path, threads, "cpu", batch),
                    warmup,
                    min_iterations,
                    min_seconds,
                )
                record(
                    variant, "pytorch", "cpu", threads, size, stats, file_size_kb(path)
                )
            for variant, filename in ONNX_VARIANTS.items():
                path = onnx_dir / filename
                if not path.exists():
                    continue
                stats = measure(
                    _ort_runner(path, threads, "CPUExecutionProvider", batch),
                    warmup,
                    min_iterations,
                    min_seconds,
                )
                record(
                    variant,
                    "onnxruntime",
                    "cpu",
                    threads,
                    size,
                    stats,
                    file_size_kb(path),
                )

        for provider in accelerators:
            device = "cuda" if provider.startswith("CUDA") else "coreml_gpu"
            for variant in ("onnx_fp32", "onnx_pruned"):
                path = onnx_dir / ONNX_VARIANTS[variant]
                try:
                    runner = _ort_runner(path, 0, provider, batch)
                    stats = measure(runner, warmup, min_iterations, min_seconds)
                except (
                    Exception
                ) as exc:  # noqa: BLE001 - провайдер может не поддержать граф
                    print(f"{variant} {device}: пропущено ({exc})")
                    continue
                record(
                    variant, "onnxruntime", device, 0, size, stats, file_size_kb(path)
                )
        if torch.cuda.is_available():
            stats = measure(
                _torch_runner(nn_dir / "model.pt", 1, "cuda", batch),
                warmup,
                min_iterations,
                min_seconds,
            )
            record("pytorch_fp32", "pytorch", "cuda", 0, size, stats, None)

    preprocessing = []
    raw = test_df[RAW_FEATURES]
    for size in batch_sizes:
        sample = raw.sample(n=size, replace=size > len(raw), random_state=42)
        records_batch = sample.to_dict(orient="records")
        paths = {
            "pandas": lambda: encoder.encode_raw(pd.DataFrame(records_batch)),
            "numpy": lambda: encoder.encode_records(records_batch),
        }
        for method, fn in paths.items():
            stats = measure(fn, 5, min_iterations // 2, min_seconds / 2)
            preprocessing.append({"method": method, "batch_size": size, **stats})
            print(f"preprocessing {method:<6} b={size:<5} p50={stats['p50_ms']:.3f}ms")

    payload = {
        "system": system_info(label),
        "grid": {"batch_sizes": batch_sizes, "threads": threads_grid},
        "accelerators": accelerators
        + (["torch.cuda"] if torch.cuda.is_available() else []),
        "results": records,
        "preprocessing": preprocessing,
    }
    destination = reports_dir() / "benchmark" / f"results_{label}.json"
    write_json(destination, payload)
    print(f"Результаты: {destination}")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Бенчмарк инференса")
    parser.add_argument(
        "--label", default=os.environ.get("BENCHMARK_INSTANCE_LABEL", "local")
    )
    parser.add_argument("--quick", action="store_true", help="Короткий прогон для CI")
    parser.add_argument(
        "--threads",
        type=int,
        nargs="+",
        default=None,
        help="Сетка потоков вместо params",
    )
    args = parser.parse_args()
    run_benchmark(args.label, quick=args.quick, threads=args.threads)


if __name__ == "__main__":
    main()
