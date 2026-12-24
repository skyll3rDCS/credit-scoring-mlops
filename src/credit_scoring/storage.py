"""Чтение и запись текстовых файлов локально или в Object Storage (s3://)"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_S3_ENDPOINT = "https://storage.yandexcloud.net"


def _s3_filesystem():
    import s3fs

    return s3fs.S3FileSystem(
        client_kwargs={
            "endpoint_url": os.environ.get("S3_ENDPOINT_URL", DEFAULT_S3_ENDPOINT),
            "region_name": os.environ.get("AWS_DEFAULT_REGION", "ru-central1"),
        }
    )


def read_text(uri: str) -> str:
    if uri.startswith("s3://"):
        with _s3_filesystem().open(
            uri[len("s3://") :], "r", encoding="utf-8"
        ) as handle:
            return handle.read()
    return Path(uri).read_text(encoding="utf-8")


def write_text(uri: str, text: str) -> None:
    if uri.startswith("s3://"):
        with _s3_filesystem().open(
            uri[len("s3://") :], "w", encoding="utf-8"
        ) as handle:
            handle.write(text)
        return
    path = Path(uri)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def exists(uri: str) -> bool:
    if uri.startswith("s3://"):
        return _s3_filesystem().exists(uri[len("s3://") :])
    return Path(uri).exists()
