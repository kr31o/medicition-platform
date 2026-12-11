"""وثائق الصيدلية: رفع وحفظ وتنزيل وحذف (FR-PHARM-05).

قاعدة البيانات تحفظ البيانات الوصفية، والملف على القرص المحلي [إضافة].
قرارات أمنية:

- نوع الملف يُحدد من أول بايتاته (magic bytes) لا من امتداده ولا من
  Content-Type الذي يرسله العميل؛ كلاهما يزوّر بسهولة.
- اسم الملف على القرص UUID يولّده الخادم. الاسم الأصلي يُحفظ في قاعدة
  البيانات للعرض فقط ولا يلمس نظام الملفات (لا path traversal).
- الكتابة إلى ملف مؤقت ثم rename ذري: لا يوجد ملف نصف مكتوب أبدًا.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.datastructures import FileStorage

from app.config import settings
from app.models import ACTIVE, OutboxEvent, Pharmacy, PharmacyDocument, SUSPENDED
from medplat.web import ApiError, Conflict, NotFound
from medplat.events import record_event
from medplat.security import Principal, actor_of

logger = logging.getLogger(__name__)

_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
)

# بعد الاعتماد تصبح الوثائق دليل القرار الذي اتُّخذ؛ حذفها يمحو الدليل.
_DELETABLE_STATUSES_EXCLUDED = (ACTIVE, SUSPENDED)


class UnsupportedFileType(ApiError):
    status, code = 415, "UNSUPPORTED_FILE_TYPE"


@dataclass(frozen=True, slots=True)
class StoredFile:
    storage_key: str
    content_type: str
    size_bytes: int
    sha256: str


def detect_content_type(head: bytes) -> tuple[str, str] | None:
    for signature, content_type, extension in _SIGNATURES:
        if head.startswith(signature):
            return content_type, extension
    return None


def clean_filename(raw: str | None) -> str:
    """اسم للعرض فقط: بلا مسار، بلا محارف تحكم، بطول معقول."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFC", name)
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name or "document")[:200]


def _pharmacy_dir(pharmacy: Pharmacy) -> Path:
    return settings().upload_dir / pharmacy.public_id


def file_path(pharmacy: Pharmacy, document: PharmacyDocument) -> Path:
    return _pharmacy_dir(pharmacy) / document.storage_key


def store(pharmacy: Pharmacy, upload: FileStorage) -> StoredFile:
    limit = settings().upload_max_bytes
    head = upload.stream.read(16)
    detected = detect_content_type(head)
    if detected is None:
        raise UnsupportedFileType("Only PDF, PNG or JPEG files are accepted.")
    content_type, extension = detected

    directory = _pharmacy_dir(pharmacy)
    directory.mkdir(parents=True, exist_ok=True)
    storage_key = f"{uuid4()}{extension}"
    final_path = directory / storage_key
    temp_path = directory / f".{storage_key}.part"

    digest = hashlib.sha256()
    size = 0
    try:
        with open(temp_path, "wb") as handle:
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
        os.replace(temp_path, final_path)
    finally:
        temp_path.unlink(missing_ok=True)

    return StoredFile(storage_key=storage_key, content_type=content_type, size_bytes=size, sha256=digest.hexdigest())


def remove_file(pharmacy: Pharmacy, storage_key: str) -> None:
    try:
        (_pharmacy_dir(pharmacy) / storage_key).unlink(missing_ok=True)
    except OSError:
        # ملف يتيم على القرص لا يضر أحدًا؛ يُسجَّل ولا يُفشل الطلب.
        logger.warning("Could not remove document file %s", storage_key)


def view(document: PharmacyDocument) -> dict[str, Any]:
    return {
        "id": document.public_id,
        "document_type": document.document_type,
        "original_filename": document.original_filename,
        "content_type": document.content_type,
        "size_bytes": document.size_bytes,
        "sha256": document.sha256,
        "created_at": document.created_at,
    }


def list_for(session: Session, pharmacy: Pharmacy) -> list[PharmacyDocument]:
    return list(
        session.scalars(
            select(PharmacyDocument)
            .where(PharmacyDocument.pharmacy_id == pharmacy.id)
            .order_by(PharmacyDocument.created_at, PharmacyDocument.id)
        ).all()
    )


def get_for(session: Session, pharmacy: Pharmacy, public_id: str) -> PharmacyDocument:
    """الوثيقة ضمن هذه الصيدلية فقط. وثيقة صيدلية أخرى = غير موجودة (404)."""
    document = session.scalar(
        select(PharmacyDocument).where(
            PharmacyDocument.pharmacy_id == pharmacy.id,
            PharmacyDocument.public_id == public_id,
        )
    )
    if document is None:
        raise NotFound("Document not found.", code="DOCUMENT_NOT_FOUND")
    return document


def check_capacity(session: Session, pharmacy: Pharmacy) -> None:
    count = session.scalar(
        select(func.count()).select_from(PharmacyDocument).where(PharmacyDocument.pharmacy_id == pharmacy.id)
    )
    if (count or 0) >= settings().max_documents:
        raise Conflict(
            f"A pharmacy can keep at most {settings().max_documents} documents.",
            code="DOCUMENT_LIMIT_REACHED",
        )


def record_upload(
    session: Session,
    pharmacy: Pharmacy,
    *,
    stored: StoredFile,
    document_type: str,
    original_filename: str,
    principal: Principal,
) -> PharmacyDocument:
    document = PharmacyDocument(
        pharmacy_id=pharmacy.id,
        document_type=document_type,
        original_filename=original_filename,
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        storage_key=stored.storage_key,
        uploaded_by_ref=principal.user_ref,
    )
    session.add(document)
    session.flush()
    record_event(
        session,
        OutboxEvent,
        event_type="PharmacyDocumentUploaded",
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "document_ref": document.public_id,
            "document_type": document_type,
            "content_type": stored.content_type,
            "size_bytes": stored.size_bytes,
            "sha256": stored.sha256,
            "actor": actor_of(principal),
        },
    )
    return document


def delete(session: Session, pharmacy: Pharmacy, document: PharmacyDocument, principal: Principal) -> str:
    if pharmacy.status in _DELETABLE_STATUSES_EXCLUDED:
        raise Conflict(
            "Documents cannot be deleted after the pharmacy has been approved.",
            code="DOCUMENT_LOCKED",
            details={"status": pharmacy.status},
        )
    storage_key = document.storage_key
    record_event(
        session,
        OutboxEvent,
        event_type="PharmacyDocumentDeleted",
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "document_ref": document.public_id,
            "document_type": document.document_type,
            "sha256": document.sha256,
            "actor": actor_of(principal),
        },
    )
    session.delete(document)
    return storage_key
