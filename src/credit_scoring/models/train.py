"""Стадия train: обучение MLP, ранняя остановка и логирование в MLflow"""

from __future__ import annotations

import copy
import random
import time
from dataclasses import dataclass

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import mlflow  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import torch  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402
from sklearn.model_selection import train_test_split  # noqa: E402
from torch import nn  # noqa: E402
from torch.utils.data import DataLoader, TensorDataset  # noqa: E402

from credit_scoring.config import (  # noqa: E402
    data_dir,
    load_params,
    models_dir,
    reports_dir,
)
from credit_scoring.data.features import TARGET, model_matrix  # noqa: E402
from credit_scoring.models.encoder import FeatureEncoder  # noqa: E402
from credit_scoring.models.metrics import classification_metrics  # noqa: E402
from credit_scoring.models.network import (  # noqa: E402
    CreditScoringNet,
    predict_proba,
    save_checkpoint,
)
from credit_scoring.tracking import configure_tracking, write_json  # noqa: E402


@dataclass
class FitConfig:
    learning_rate: float
    weight_decay: float
    batch_size: int
    max_epochs: int
    patience: int
    seed: int


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def fit_network(
    net: CreditScoringNet,
    x_train: np.ndarray,
    y_train: np.ndarray,
    x_val: np.ndarray,
    y_val: np.ndarray,
    config: FitConfig,
    log_prefix: str = "",
) -> tuple[CreditScoringNet, list[dict]]:
    """Обучает сеть, возвращает веса эпохи с лучшим ROC-AUC на валидации"""
    set_seed(config.seed)
    loader = DataLoader(
        TensorDataset(
            torch.tensor(np.array(x_train, dtype=np.float32)),
            torch.tensor(np.array(y_train, dtype=np.float32)),
        ),
        batch_size=config.batch_size,
        shuffle=True,
        generator=torch.Generator().manual_seed(config.seed),
    )
    x_val_tensor = torch.tensor(np.array(x_val, dtype=np.float32))
    y_val_tensor = torch.tensor(np.array(y_val, dtype=np.float32))
    optimizer = torch.optim.AdamW(
        net.parameters(), lr=config.learning_rate, weight_decay=config.weight_decay
    )
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, mode="max", factor=0.5, patience=max(1, config.patience // 3)
    )
    loss_fn = nn.BCEWithLogitsLoss()
    history: list[dict] = []
    best_auc, best_state, stale = -1.0, None, 0

    for epoch in range(1, config.max_epochs + 1):
        net.train()
        total, seen = 0.0, 0
        for features, target in loader:
            optimizer.zero_grad()
            loss = loss_fn(net(features), target)
            loss.backward()
            optimizer.step()
            total += loss.item() * len(target)
            seen += len(target)
        net.eval()
        with torch.no_grad():
            logits = net(x_val_tensor)
            val_loss = float(loss_fn(logits, y_val_tensor))
            val_auc = float(roc_auc_score(y_val, torch.sigmoid(logits).numpy()))
        scheduler.step(val_auc)
        record = {
            "epoch": epoch,
            "train_loss": total / seen,
            "val_loss": val_loss,
            "val_roc_auc": val_auc,
            "lr": optimizer.param_groups[0]["lr"],
        }
        history.append(record)
        if mlflow.active_run() is not None:
            mlflow.log_metrics(
                {f"{log_prefix}{key}": value for key, value in record.items()},
                step=epoch,
            )
        if val_auc > best_auc + 1e-4:
            best_auc, best_state, stale = val_auc, copy.deepcopy(net.state_dict()), 0
        else:
            stale += 1
            if stale >= config.patience:
                break

    if best_state is not None:
        net.load_state_dict(best_state)
    net.eval()
    return net, history


def load_split():
    processed = data_dir() / "processed"
    train_df = pd.read_csv(processed / "train.csv")
    test_df = pd.read_csv(processed / "test.csv")
    return train_df, test_df


def encoded_splits(params: dict):
    """train/val/test в виде матриц энкодера; val отрезается от train"""
    train_df, test_df = load_split()
    train_part, val_part = train_test_split(
        train_df,
        test_size=float(params["validation_size"]),
        random_state=int(params["random_state"]),
        stratify=train_df[TARGET],
    )
    encoder = FeatureEncoder.fit(model_matrix(train_part))

    def encode(frame: pd.DataFrame):
        return encoder.transform(model_matrix(frame)), frame[TARGET].to_numpy(int)

    return encoder, encode(train_part), encode(val_part), encode(test_df)


def fit_config(params: dict, epochs: int | None = None) -> FitConfig:
    return FitConfig(
        learning_rate=float(params["learning_rate"]),
        weight_decay=float(params["weight_decay"]),
        batch_size=int(params["batch_size"]),
        max_epochs=int(epochs or params["max_epochs"]),
        patience=int(params["patience"]),
        seed=int(params["random_state"]),
    )


def save_learning_curve(history: list[dict], path) -> None:
    frame = pd.DataFrame(history)
    fig, (loss_ax, auc_ax) = plt.subplots(1, 2, figsize=(11, 4))
    loss_ax.plot(frame["epoch"], frame["train_loss"], label="train")
    loss_ax.plot(frame["epoch"], frame["val_loss"], label="validation")
    loss_ax.set_title("BCE loss")
    loss_ax.set_xlabel("Эпоха")
    loss_ax.legend()
    auc_ax.plot(frame["epoch"], frame["val_roc_auc"], color="#1d4e89")
    auc_ax.set_title("ROC-AUC на валидации")
    auc_ax.set_xlabel("Эпоха")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=120)
    plt.close(fig)


def run_training() -> dict:
    params = load_params()["train"]
    set_seed(int(params["random_state"]))
    encoder, (x_train, y_train), (x_val, y_val), (x_test, y_test) = encoded_splits(
        params
    )
    net = CreditScoringNet(
        n_features=encoder.n_features,
        hidden_sizes=[int(size) for size in params["hidden_sizes"]],
        dropout=float(params["dropout"]),
    )
    net.set_normalization(x_train)

    configure_tracking(params["experiment_name"])
    with mlflow.start_run(run_name="mlp_train") as run:
        mlflow.log_params(
            {
                "architecture": "mlp",
                "hidden_sizes": str(net.hidden_sizes),
                "dropout": net.dropout_rate,
                "n_features": encoder.n_features,
                "n_parameters": net.n_parameters(),
                **{
                    key: params[key]
                    for key in (
                        "learning_rate",
                        "weight_decay",
                        "batch_size",
                        "max_epochs",
                        "patience",
                        "validation_size",
                    )
                },
            }
        )
        started = time.perf_counter()
        net, history = fit_network(
            net, x_train, y_train, x_val, y_val, fit_config(params)
        )
        train_seconds = time.perf_counter() - started

        threshold = float(params["threshold"])
        test_metrics = classification_metrics(
            y_test, predict_proba(net, x_test), threshold
        )
        val_metrics = classification_metrics(
            y_val, predict_proba(net, x_val), threshold
        )
        mlflow.log_metrics({f"test_{k}": v for k, v in test_metrics.items()})
        mlflow.log_metric("best_val_roc_auc", val_metrics["roc_auc"])
        mlflow.log_metric("train_seconds", train_seconds)

        nn_dir = models_dir() / "nn"
        checkpoint = nn_dir / "model.pt"
        save_checkpoint(net, checkpoint)
        encoder_path = nn_dir / "encoder.json"
        encoder_path.write_text(encoder.to_json(), encoding="utf-8")
        curve = reports_dir() / "figures" / "nn_learning_curve.png"
        save_learning_curve(history, curve)
        for artifact in (checkpoint, encoder_path, curve):
            mlflow.log_artifact(str(artifact), artifact_path="nn")

        payload = {
            "mlflow_run_id": run.info.run_id,
            "architecture": {**net.config(), "n_parameters": net.n_parameters()},
            "epochs_trained": len(history),
            "best_epoch": int(max(history, key=lambda r: r["val_roc_auc"])["epoch"]),
            "train_seconds": round(train_seconds, 2),
            "threshold": threshold,
            "rows": {
                "train": len(y_train),
                "validation": len(y_val),
                "test": len(y_test),
            },
            "validation_metrics": val_metrics,
            "test_metrics": test_metrics,
        }
        write_json(reports_dir() / "train_metrics.json", payload)

    print(
        f"MLP {net.hidden_sizes}: эпох {len(history)}, "
        f"test ROC-AUC={test_metrics['roc_auc']:.4f}, "
        f"precision={test_metrics['precision']:.4f}, "
        f"recall={test_metrics['recall']:.4f}, f1={test_metrics['f1']:.4f}"
    )
    return payload


def main() -> None:
    run_training()


if __name__ == "__main__":
    main()
