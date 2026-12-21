from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from flask import send_file
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.datastructures import FileStorage

from app.config import settings
from app.models import ACTIVE, OutboxEvent, Pharmacy, PharmacyDocument, SUSPENDED
from medplat.uploads import StoredFile, save_upload
from medplat.web import Conflict, NotFound
from medplat.events import record_event
from medplat.security import Principal, actor_of

logger = logging.getLogger(__name__)

_DELETABLE_STATUSES_EXCLUDED = (ACTIVE, SUSPENDED)


def _pharmacy_dir(pharmacy: Pharmacy) -> Path:
    return settings().upload_dir / pharmacy.public_id


def file_path(pharmacy: Pharmacy, document: PharmacyDocument) -> Path:
    return _pharmacy_dir(pharmacy) / document.storage_key


def store(pharmacy: Pharmacy, upload: FileStorage) -> StoredFile:
    return save_upload(
        upload,
        directory=_pharmacy_dir(pharmacy),
        limit=settings().upload_max_bytes,
        invalid_type_message="Only PDF, PNG or JPEG files are accepted.",
    )


def remove_file(pharmacy: Pharmacy, storage_key: str) -> None:
    try:
        (_pharmacy_dir(pharmacy) / storage_key).unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove document file %s", storage_key)


def format_document(document: PharmacyDocument) -> dict[str, Any]:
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


def download_file(pharmacy: Pharmacy, document: PharmacyDocument):
    path = file_path(pharmacy, document)
    if not path.is_file():
        raise NotFound("Document file is missing.", code="DOCUMENT_FILE_MISSING")
    response = send_file(
        path,
        mimetype=document.content_type,
        as_attachment=True,
        download_name=document.original_filename,
        max_age=0,
    )
    response.headers["Cache-Control"] = "no-store"
    return response
