"""Сводный отчет BENCHMARK.md: конвертация, оптимизация, латентность, нагрузка.

Источники в reports/:
- onnx_validation.json, optimization.json - стадии export_onnx и optimize;
- benchmark/results_<label>.json - бенчмарк модели на разных "инстансах";
- benchmark/http_<label>.json - нагрузочный тест HTTP API (scripts/loadtest.sh).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from credit_scoring.config import reports_dir  # noqa: E402

SLO_P95_MS = 50.0
TARGET_PEAK_RPS = 500
HEADROOM = 0.7


def _replicas(count: int) -> str:
    rest = abs(count) % 100
    if 11 <= rest <= 14:
        word = "реплик"
    elif rest % 10 == 1:
        word = "реплика"
    elif rest % 10 in (2, 3, 4):
        word = "реплики"
    else:
        word = "реплик"
    return f"{count} {word}"


def _load(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _table(frame: pd.DataFrame, floatfmt: str = "{:.4f}") -> str:
    def fmt(value):
        if isinstance(value, float):
            if math.isnan(value):
                return "-"
            return floatfmt.format(value)
        return str(value)

    header = "| " + " | ".join(str(column) for column in frame.columns) + " |"
    divider = "| " + " | ".join("---" for _ in frame.columns) + " |"
    rows = [
        "| " + " | ".join(fmt(value) for value in row) + " |" for row in frame.values
    ]
    return "\n".join([header, divider, *rows])


def _results_frame(runs: list[dict]) -> pd.DataFrame:
    rows = []
    for run in runs:
        label = run["system"]["label"]
        for item in run["results"]:
            rows.append({"label": label, **item})
    return pd.DataFrame(rows)


def _environment_section(runs: list[dict]) -> list[str]:
    frame = pd.DataFrame(
        [
            {
                "метка": run["system"]["label"],
                "CPU": run["system"]["cpu"],
                "vCPU": run["system"]["logical_cpus"],
                "лимит CPU": run["system"].get("cpu_limit") or "-",
                "GPU": run["system"].get("gpu") or "-",
                "ускорители ORT": ", ".join(run.get("accelerators") or []) or "-",
                "onnxruntime": run["system"]["onnxruntime"],
                "torch": run["system"]["torch"],
            }
            for run in runs
        ]
    )
    return ["## Окружения", "", _table(frame), ""]


def _validation_section(validation: dict | None) -> list[str]:
    if not validation:
        return []
    checks = pd.DataFrame(validation["checks"])
    checks["passed"] = checks["passed"].map({True: "OK", False: "FAIL"})
    return [
        "## Корректность конвертации PyTorch -> ONNX",
        "",
        f"Сравнение на {validation['rows_compared']} строках теста: "
        f"max |p_torch - p_onnx| = {validation['max_abs_diff']:.2e}, "
        f"совпадение классов {validation['class_agreement']:.4%}, "
        f"ROC-AUC PyTorch {validation['pytorch_metrics']['roc_auc']:.4f} / "
        f"ONNX {validation['onnx_metrics']['roc_auc']:.4f}.",
        "",
        _table(
            checks.rename(
                columns={"check": "проверка", "passed": "итог", "detail": "детали"}
            )
        ),
        "",
    ]


def _optimization_section(optimization: dict | None) -> list[str]:
    if not optimization:
        return []
    frame = pd.DataFrame(optimization["variants"])[
        [
            "variant",
            "size_kb",
            "size_ratio_vs_fp32",
            "n_parameters",
            "roc_auc",
            "auc_drop_vs_fp32",
            "class_agreement_vs_fp32",
            "max_abs_diff_vs_fp32",
            "accepted",
        ]
    ].rename(
        columns={
            "variant": "вариант",
            "size_kb": "размер, KB",
            "size_ratio_vs_fp32": "доля от fp32",
            "n_parameters": "параметры",
            "roc_auc": "ROC-AUC",
            "auc_drop_vs_fp32": "падение AUC",
            "class_agreement_vs_fp32": "совпадение классов",
            "max_abs_diff_vs_fp32": "max |dp|",
            "accepted": "допустим",
        }
    )
    before = optimization["pruned_before_finetune"]["roc_auc"]
    return [
        "## Оптимизация: квантизация и прунинг",
        "",
        f"Порог допустимого падения ROC-AUC: {optimization['max_auc_drop']}. "
        f"Прунинг удаляет {optimization['prune_ratio']:.0%} нейронов каждого "
        f"скрытого слоя (L1-норма весов), сеть становится "
        f"{optimization['pruned_hidden_sizes']}. Сразу после прунинга ROC-AUC "
        f"{before:.4f}, после {optimization['finetune_epochs']} эпох дообучения - "
        "значение из таблицы.",
        "",
        _table(frame),
        "",
    ]


def _latency_section(frame: pd.DataFrame, figures: Path) -> list[str]:
    lines = ["## Латентность и пропускная способность модели", ""]
    for label, group in frame.groupby("label", sort=False):
        cpu = group[group["device"] == "cpu"]
        threads = sorted(cpu["threads"].unique())
        one_thread = cpu[cpu["threads"] == threads[0]]
        pivot = one_thread.pivot_table(
            index="variant", columns="batch_size", values="p50_ms", sort=False
        )
        pivot.columns = [f"b={column}, p50 мс" for column in pivot.columns]
        lines += [
            f"### {label}: медианная латентность вызова модели, {threads[0]} поток",
            "",
            _table(pivot.reset_index().rename(columns={"variant": "вариант"})),
            "",
        ]
        torch_b1 = one_thread.query("variant == 'pytorch_fp32' and batch_size == 1")
        onnx_b1 = one_thread.query("variant == 'onnx_fp32' and batch_size == 1")
        if not torch_b1.empty and not onnx_b1.empty:
            speedup = torch_b1["p50_ms"].iloc[0] / onnx_b1["p50_ms"].iloc[0]
            lines += [
                f"ONNX Runtime против PyTorch на одной заявке: ускорение "
                f"x{speedup:.1f} (p50 {torch_b1['p50_ms'].iloc[0] * 1000:.1f} мкс -> "
                f"{onnx_b1['p50_ms'].iloc[0] * 1000:.1f} мкс).",
                "",
            ]
        scaling = cpu[cpu["batch_size"] == cpu["batch_size"].max()].pivot_table(
            index="variant", columns="threads", values="throughput_rows_s", sort=False
        )
        scaling.columns = [f"{column} пот., строк/с" for column in scaling.columns]
        lines += [
            f"### {label}: масштабирование по потокам, batch={cpu['batch_size'].max()}",
            "",
            _table(
                scaling.reset_index().rename(columns={"variant": "вариант"}), "{:,.0f}"
            ),
            "",
        ]
        accelerated = group[group["device"] != "cpu"]
        if not accelerated.empty:
            acc = accelerated.pivot_table(
                index=["variant", "device"], columns="batch_size", values="p50_ms"
            )
            acc.columns = [f"b={column}, p50 мс" for column in acc.columns]
            lines += [
                f"### {label}: ускорители",
                "",
                _table(
                    acc.reset_index().rename(
                        columns={"variant": "вариант", "device": "устройство"}
                    )
                ),
                "",
            ]
        _plot_latency(one_thread, figures / f"latency_{label}.png", label)
        lines += [f"![latency {label}](figures/latency_{label}.png)", ""]
    return lines


def _plot_latency(frame: pd.DataFrame, path: Path, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(9, 5))
    for variant, group in frame.groupby("variant", sort=False):
        group = group.sort_values("batch_size")
        ax.plot(
            group["batch_size"], group["throughput_rows_s"], marker="o", label=variant
        )
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Размер батча")
    ax.set_ylabel("Строк в секунду")
    ax.set_title(f"Пропускная способность модели ({label}, 1 поток)")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def _preprocessing_section(runs: list[dict]) -> list[str]:
    rows = []
    for run in runs:
        for item in run.get("preprocessing", []):
            rows.append(
                {
                    "метка": run["system"]["label"],
                    "метод": item.get("method", "pandas"),
                    "batch": item["batch_size"],
                    "p50, мс": item["p50_ms"],
                    "p95, мс": item["p95_ms"],
                }
            )
    if not rows:
        return []
    return [
        "## Подготовка признаков",
        "",
        "Сырые поля заявки превращаются в 43 признака модели. Эталонный путь через "
        "pandas (как в обучении) и быстрый путь на numpy, который использует "
        "сервис; их выход совпадает побитово (тест `test_fast_encoder_matches_pandas`).",
        "",
        _table(pd.DataFrame(rows), "{:.4f}"),
        "",
    ]


def _http_section(http_runs: list[dict]) -> tuple[list[str], pd.DataFrame | None]:
    if not http_runs:
        return [], None
    frame = pd.DataFrame(http_runs)
    frame["rps_per_vcpu"] = frame["rps"] / frame["cpus"]
    shown = frame[
        [
            "label",
            "cpus",
            "users",
            "rps",
            "rps_per_vcpu",
            "p50_ms",
            "p95_ms",
            "p99_ms",
            "error_rate",
        ]
    ].rename(
        columns={
            "label": "конфигурация",
            "cpus": "vCPU",
            "users": "пользователи",
            "rps": "RPS",
            "rps_per_vcpu": "RPS на vCPU",
            "p50_ms": "p50, мс",
            "p95_ms": "p95, мс",
            "p99_ms": "p99, мс",
            "error_rate": "ошибки",
        }
    )
    return [
        "## Нагрузочное тестирование HTTP API",
        "",
        "Контейнер API запускался с лимитом `--cpus` (эмуляция инстансов с 0.5, 1, 2 "
        "и 4 vCPU, uvicorn-воркеров столько же, сколько vCPU), нагрузку давал Locust "
        "в отдельном контейнере (4 процесса), запрос - `POST /predict` со случайным "
        "клиентом из теста, кеш Redis выключен. Второй vCPU на один воркер почти не "
        "дает прироста: запрос сериализуется GIL Python.",
        "",
        _table(shown, "{:.2f}"),
        "",
    ], frame


def _recommendation_section(
    optimization: dict | None, model_frame: pd.DataFrame, http: pd.DataFrame | None
) -> list[str]:
    lines = ["## Рекомендация для продакшена", ""]
    if optimization:
        accepted = [item for item in optimization["variants"] if item["accepted"]]
        cpu_b1 = model_frame.query(
            "device == 'cpu' and batch_size == 1 and threads == 1"
        )
        latency = cpu_b1.groupby("variant")["p50_ms"].median().to_dict()
        best = min(
            accepted,
            key=lambda item: (
                latency.get(f"onnx_{item['variant']}", 1e9),
                item["size_kb"],
            ),
        )
        lines += [
            f"- Модель: `{best['variant']}` (`{Path(best['file']).name}`): "
            f"{best['size_kb']:.0f} KB, ROC-AUC {best['roc_auc']:.4f}, p50 одной заявки "
            f"{latency.get('onnx_' + best['variant'], float('nan')) * 1000:.1f} мкс. "
            "Эталон `fp32` остается вариантом A в A/B-тесте.",
        ]
    if http is not None and not http.empty:
        within = http[(http["p95_ms"] <= SLO_P95_MS) & (http["error_rate"] < 0.001)]
        pool = within if not within.empty else http
        best = pool.sort_values(["rps_per_vcpu", "rps"], ascending=False).iloc[0]
        per_pod = float(best["rps"])
        replicas = max(2, math.ceil(TARGET_PEAK_RPS / (per_pod * HEADROOM)))
        lines += [
            f"- Под API: {best['cpus']:g} vCPU ({best['label']}): {per_pod:.0f} RPS при "
            f"p95 {best['p95_ms']:.1f} мс; лучший RPS на vCPU в рамках SLO p95 <= "
            f"{SLO_P95_MS:.0f} мс.",
            f"- Для пика {TARGET_PEAK_RPS} RPS с запасом {1 - HEADROOM:.0%}: "
            f"{_replicas(replicas)}, HPA по CPU 70%, минимум 2 реплики в разных зонах.",
        ]
    lines += [
        "- GPU для этой модели не нужен: вызов MLP занимает микросекунды, а "
        "копирование батча на устройство и обратно стоит дороже самого расчета. "
        "GPU-нода в Terraform (масштабируется с нуля) нужна для обучения и для "
        "запуска того же бенчмарка джобой `deployment/kubernetes/jobs/benchmark-gpu.yaml`.",
        "",
    ]
    return lines


def render_report() -> Path:
    root = reports_dir()
    bench_dir = root / "benchmark"
    runs = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(bench_dir.glob("results_*.json"))
    ]
    http_runs = []
    for path in sorted(bench_dir.glob("http_*.json")):
        http_runs.extend(json.loads(path.read_text(encoding="utf-8")))
    validation = _load(root / "onnx_validation.json")
    optimization = _load(root / "optimization.json")
    model_frame = _results_frame(runs) if runs else pd.DataFrame()

    lines = [
        "# Benchmark: подготовка модели к промышленной эксплуатации",
        "",
        "Файл генерируется `python -m credit_scoring.optimization.report` "
        "(стадия DVC `benchmark`). Цифры - медиана по повторам, время в "
        "миллисекундах, если не указано иное.",
        "",
    ]
    if runs:
        lines += _environment_section(runs)
    lines += _validation_section(validation)
    lines += _optimization_section(optimization)
    if runs:
        lines += _latency_section(model_frame, bench_dir / "figures")
        lines += _preprocessing_section(runs)
    http_lines, http_frame = _http_section(http_runs)
    lines += http_lines
    if runs:
        lines += _recommendation_section(optimization, model_frame, http_frame)

    destination = bench_dir / "BENCHMARK.md"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines), encoding="utf-8")
    print(f"Отчет: {destination}")
    return destination


def main() -> None:
    render_report()


if __name__ == "__main__":
    main()
