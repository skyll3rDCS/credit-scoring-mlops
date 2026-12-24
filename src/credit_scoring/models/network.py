"""Полносвязная сеть для табличного скоринга"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import torch
from torch import nn


class CreditScoringNet(nn.Module):
    """MLP: стандартизация -> [Linear -> ReLU -> Dropout] x N -> Linear.

    Среднее и стандартное отклонение признаков хранятся в буферах, поэтому
    нормализация попадает в ONNX-граф и сервису не нужен отдельный scaler.
    forward возвращает логит дефолта.
    """

    def __init__(self, n_features: int, hidden_sizes: list[int], dropout: float):
        super().__init__()
        self.n_features = n_features
        self.hidden_sizes = list(hidden_sizes)
        self.dropout_rate = float(dropout)
        self.register_buffer("mean", torch.zeros(n_features))
        self.register_buffer("std", torch.ones(n_features))
        sizes = [n_features, *self.hidden_sizes]
        self.hidden = nn.ModuleList(
            nn.Linear(sizes[index], sizes[index + 1])
            for index in range(len(self.hidden_sizes))
        )
        self.output = nn.Linear(sizes[-1], 1)
        self.dropout = nn.Dropout(self.dropout_rate)

    def set_normalization(self, features: np.ndarray) -> None:
        mean = features.mean(axis=0)
        std = features.std(axis=0)
        std[std < 1e-6] = 1.0
        self.mean.copy_(torch.as_tensor(mean, dtype=torch.float32))
        self.std.copy_(torch.as_tensor(std, dtype=torch.float32))

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        hidden = (features - self.mean) / self.std
        for layer in self.hidden:
            hidden = self.dropout(torch.relu(layer(hidden)))
        return self.output(hidden).squeeze(-1)

    def config(self) -> dict:
        return {
            "n_features": self.n_features,
            "hidden_sizes": self.hidden_sizes,
            "dropout": self.dropout_rate,
        }

    def n_parameters(self) -> int:
        return sum(parameter.numel() for parameter in self.parameters())


class ProbabilityModel(nn.Module):
    """Обертка для экспорта: на выходе вероятность дефолта, а не логит"""

    def __init__(self, net: CreditScoringNet):
        super().__init__()
        self.net = net

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        return torch.sigmoid(self.net(features))


def save_checkpoint(net: CreditScoringNet, path: Path, extra: dict | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {"config": net.config(), "state_dict": net.state_dict(), **(extra or {})},
        path,
    )


def load_checkpoint(path: Path) -> CreditScoringNet:
    payload = torch.load(path, map_location="cpu", weights_only=False)  # nosec B614
    net = CreditScoringNet(**payload["config"])
    net.load_state_dict(payload["state_dict"])
    net.eval()
    return net


@torch.no_grad()
def predict_proba(net: CreditScoringNet, features: np.ndarray) -> np.ndarray:
    net.eval()
    tensor = torch.tensor(np.array(features, dtype=np.float32))
    return torch.sigmoid(net(tensor)).numpy()
