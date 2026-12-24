"""Имитация потока новых заявок для мониторинга.

Сценарии строятся из отложенного теста (модель его не видела):
- none - случайная выборка, распределения совпадают с обучением;
- covariate - другая аудитория: больше молодых клиентов с малым лимитом,
  связь признаков и дефолта прежняя (метки настоящие);
- concept - признаки те же, но меняется поведение: часть просрочивших
  клиентов начинает платить, а часть аккуратных при высокой загрузке
  лимита уходит в дефолт (например, после изменения условий рынка).

Батч сохраняется в CSV и при необходимости отправляется в API, чтобы
предсказания попали в Prometheus и Loki.
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from credit_scoring.config import data_dir, load_params
from credit_scoring.data.features import RAW_FEATURES, TARGET

SCENARIOS = ("none", "covariate", "concept")


def make_batch(
    test_df: pd.DataFrame, scenario: str, size: int, seed: int
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    if scenario == "covariate":
        young = (test_df["AGE"] < 30).to_numpy()
        small_limit = (test_df["LIMIT_BAL"] <= 100_000).to_numpy()
        weights = np.where(
            young & small_limit, 12.0, np.where(young | small_limit, 3.0, 0.3)
        )
        weights = weights / weights.sum()
        rows = rng.choice(
            len(test_df), size=size, replace=size > len(test_df), p=weights
        )
        batch = test_df.iloc[rows].copy()
    else:
        batch = test_df.sample(
            n=size, replace=size > len(test_df), random_state=seed
        ).copy()

    if scenario == "concept":
        late = (batch["PAY_0"] >= 1).to_numpy()
        utilization = (
            batch["BILL_AMT1"] / batch["LIMIT_BAL"].replace(0, np.nan)
        ).fillna(0)
        loaded = ((batch["PAY_0"] <= 0) & (utilization > 0.5)).to_numpy()
        target = batch[TARGET].to_numpy().copy()
        target[late & (rng.random(len(batch)) < 0.6)] = 0
        target[loaded & (rng.random(len(batch)) < 0.45)] = 1
        batch[TARGET] = target

    batch = batch.reset_index(drop=True)
    batch.insert(
        0, "request_id", [f"sim-{scenario}-{seed}-{i}" for i in range(len(batch))]
    )
    return batch[["request_id", *RAW_FEATURES, TARGET]]


def send_to_api(batch: pd.DataFrame, api_url: str, chunk: int = 500) -> int:
    endpoint = api_url.rstrip("/") + "/predict/batch"
    sent = 0
    for start in range(0, len(batch), chunk):
        part = batch.iloc[start : start + chunk]
        records = json.loads(part[RAW_FEATURES].to_json(orient="records"))
        for record, request_id in zip(records, part["request_id"]):
            record["client_id"] = request_id
        request = urllib.request.Request(
            endpoint,
            data=json.dumps({"records": records}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310
            sent += len(json.loads(response.read())["predictions"])
    return sent


def main() -> None:
    params = load_params()
    parser = argparse.ArgumentParser(description="Имитация новых заявок")
    parser.add_argument("--scenario", choices=SCENARIOS, default="none")
    parser.add_argument(
        "--size", type=int, default=int(params["monitoring"]["sample_size"])
    )
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--api-url", default=None, help="Отправить батч в API")
    args = parser.parse_args()

    test_df = pd.read_csv(data_dir() / "processed" / "test.csv")
    batch = make_batch(test_df, args.scenario, args.size, args.seed)
    output = args.output or data_dir() / "current" / f"current_{args.scenario}.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    batch.to_csv(output, index=False)
    print(
        f"{args.scenario}: {len(batch)} заявок, доля дефолтов {batch[TARGET].mean():.3f}"
    )
    print(f"CSV: {output}")
    if args.api_url:
        print(f"Отправлено в API: {send_to_api(batch, args.api_url)}")


if __name__ == "__main__":
    main()
