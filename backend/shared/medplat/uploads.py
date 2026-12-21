from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from werkzeug.datastructures import FileStorage

from medplat.web import ApiError

_FILE_SIGNATURES = (
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
)


@dataclass(frozen=True, slots=True)
class StoredFile:
    storage_key: str
    content_type: str
    size_bytes: int
    sha256: str


def clean_filename(raw: str | None, *, fallback: str) -> str:
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFC", name)
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name or fallback)[:200]


def save_upload(
    upload: FileStorage, *, directory: Path, limit: int, invalid_type_message: str
) -> StoredFile:
    head = upload.stream.read(16)
    for signature, content_type, extension in _FILE_SIGNATURES:
        if head.startswith(signature):
            break
    else:
        raise ApiError(invalid_type_message, code="UNSUPPORTED_FILE_TYPE", status=415)

    directory.mkdir(parents=True, exist_ok=True)
    storage_key = f"{uuid4()}{extension}"
    temp_path = directory / f".{storage_key}.part"
    digest = hashlib.sha256()
    size = 0
    try:
        with temp_path.open("wb") as handle:
            chunk = head
            while chunk:
                size += len(chunk)
                if size > limit:
                    raise ApiError(
                        f"File is larger than {limit // (1024 * 1024)} MB.",
                        code="REQUEST_TOO_LARGE",
                        status=413,
                    )
                digest.update(chunk)
                handle.write(chunk)
                chunk = upload.stream.read(64 * 1024)
        temp_path.replace(directory / storage_key)
    finally:
        temp_path.unlink(missing_ok=True)

    return StoredFile(storage_key, content_type, size, digest.hexdigest())
