"""Загрузка датасета Default of Credit Card Clients"""

from __future__ import annotations

import io
import shutil
import urllib.request
import zipfile
from pathlib import Path

import pandas as pd

from credit_scoring.config import data_dir, load_params, project_root

UCI_ZIP_URL = (
    "https://archive.ics.uci.edu/static/public/350/"
    "default+of+credit+card+clients.zip"
)


def raw_csv_path() -> Path:
    return data_dir() / "raw" / load_params()["data"]["raw_filename"]


def _looks_like_dataset(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 1000:
        return False
    with path.open(encoding="utf-8", errors="replace") as handle:
        header = handle.readline()
    return "LIMIT_BAL" in header and "PAY_0" in header


def _fallback_copies() -> list[Path]:
    return [project_root().parent / "UCI_Credit_Card.csv"]


def _frame_from_xls(payload: bytes) -> pd.DataFrame:
    # В файле UCI две строки заголовка: коды X1/Y и человекочитаемые имена.
    frame = pd.read_excel(io.BytesIO(payload), header=1, engine="xlrd")
    frame.columns = [str(column).strip() for column in frame.columns]
    return frame


def _download_uci_zip(destination: Path) -> None:
    request = urllib.request.Request(
        UCI_ZIP_URL, headers={"User-Agent": "credit-scoring/1.0"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:  # nosec B310
        payload = response.read()
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        name = next(
            item for item in archive.namelist() if item.lower().endswith(".xls")
        )
        frame = _frame_from_xls(archive.read(name))
    frame.to_csv(destination, index=False)


def ensure_raw_data(destination: Path | None = None) -> Path:
    """Кладет CSV в data/raw: локальная копия или официальный архив UCI"""
    destination = destination or raw_csv_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if _looks_like_dataset(destination):
        return destination

    for candidate in _fallback_copies():
        if _looks_like_dataset(candidate):
            shutil.copyfile(candidate, destination)
            return destination

    try:
        _download_uci_zip(destination)
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise FileNotFoundError(
            "Не удалось получить UCI Credit Card Default. "
            f"Положите CSV в {destination}. Причина: {exc}"
        ) from exc

    if not _looks_like_dataset(destination):
        destination.unlink(missing_ok=True)
        raise FileNotFoundError(
            f"Архив UCI скачан, но таблица не похожа на датасет: {destination}"
        )
    return destination


def append_labeled_batches(destination: Path, batches: list[str]) -> int:
    """Дописывает к базовому датасету новые размеченные заявки (CSV локально или
    в s3://). Список батчей хранится в params.yaml, поэтому состав обучающих
    данных фиксируется в dvc.lock и воспроизводится по коммиту."""
    if not batches:
        return 0
    from credit_scoring.data.schema import TARGET, TARGET_ALIASES
    from credit_scoring.storage import read_text

    base = pd.read_csv(destination)
    target_names = {TARGET, *TARGET_ALIASES}
    base_target = next(
        (column for column in base.columns if column in target_names), None
    )
    frames = [base]
    for uri in batches:
        batch = pd.read_csv(io.StringIO(read_text(uri)))
        if base_target:
            batch = batch.rename(
                columns={
                    column: base_target
                    for column in batch.columns
                    if column in target_names
                }
            )
        missing = set(base.columns) - set(batch.columns) - {"ID"}
        if missing:
            raise ValueError(f"в батче {uri} нет колонок: {sorted(missing)}")
        frames.append(batch)
    merged = pd.concat(frames, ignore_index=True)
    if "ID" in merged.columns:
        next_id = int(merged["ID"].max(skipna=True) or 0) + 1
        absent = merged["ID"].isna()
        merged.loc[absent, "ID"] = range(next_id, next_id + int(absent.sum()))
        merged["ID"] = merged["ID"].astype(int)
        merged = merged.drop_duplicates(subset="ID", keep="last")
    merged[base.columns].to_csv(destination, index=False)
    return len(merged) - len(base)


def main() -> None:
    path = ensure_raw_data()
    added = append_labeled_batches(
        path, load_params()["data"].get("labeled_batches") or []
    )
    print(f"Датасет готов: {path} (+{added} новых размеченных строк)")


if __name__ == "__main__":
    main()
