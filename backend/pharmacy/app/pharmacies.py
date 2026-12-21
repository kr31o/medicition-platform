from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import opening_hours as hours
from app.config import settings
from app.models import (
    ACTIVE,
    OutboxEvent,
    PENDING_APPROVAL,
    PHARMACY_NUMBER_PREFIX,
    REJECTED,
    SUSPENDED,
    Pharmacy,
    PharmacyDocument,
    PharmacyStatusHistory,
    system_number,
    temporary_number,
)
from medplat.db import is_duplicate_key
from medplat.web import Conflict, NotFound
from medplat.events import record_event
from medplat.security import Principal, actor_of
from medplat.util import utc_now

PROFILE_FIELDS = ("name", "phone", "city", "address_line", "latitude", "longitude", *hours.HOURS_FIELDS)

TRANSITIONS: dict[str, tuple[str, str, str, bool]] = {
    "approve": (PENDING_APPROVAL, ACTIVE, "ADMIN", False),
    "reject": (PENDING_APPROVAL, REJECTED, "ADMIN", True),
    "suspend": (ACTIVE, SUSPENDED, "ADMIN", True),
    "reinstate": (SUSPENDED, ACTIVE, "ADMIN", False),
    "resubmit": (REJECTED, PENDING_APPROVAL, "PHARMACY", False),
}


def public_view(pharmacy: Pharmacy) -> dict[str, Any]:
    return {
        "id": pharmacy.public_id,
        "name": pharmacy.name,
        "phone": pharmacy.phone,
        "city": pharmacy.city,
        "address_line": pharmacy.address_line,
        "latitude": pharmacy.latitude,
        "longitude": pharmacy.longitude,
        "opening_hours": hours.hours_view(pharmacy),
        "open_now": hours.status(pharmacy, datetime.now(settings().timezone)),
    }


def owner_view(pharmacy: Pharmacy) -> dict[str, Any]:
    return {
        **public_view(pharmacy),
        "owner_user_ref": pharmacy.owner_user_ref,
        "license_number": pharmacy.license_number,
        "status": pharmacy.status,
        "status_reason": pharmacy.status_reason,
        "status_changed_at": pharmacy.status_changed_at,
        "created_at": pharmacy.created_at,
        "updated_at": pharmacy.updated_at,
    }


def history_view(row: PharmacyStatusHistory) -> dict[str, Any]:
    return {
        "from_status": row.from_status,
        "to_status": row.to_status,
        "reason": row.reason,
        "actor_role": row.actor_role,
        "actor_ref": row.actor_ref,
        "changed_at": row.changed_at,
    }


def by_owner(session: Session, user_ref: str, *, lock: bool = False) -> Pharmacy | None:
    statement = select(Pharmacy).where(Pharmacy.owner_user_ref == user_ref)
    if lock:
        statement = statement.with_for_update()
    return session.scalar(statement)


def own_pharmacy(session: Session, principal: Principal, *, lock: bool = False) -> Pharmacy:
    pharmacy = by_owner(session, principal.user_ref, lock=lock)
    if pharmacy is None:
        raise NotFound("Pharmacy profile has not been created yet.", code="PHARMACY_PROFILE_NOT_FOUND")
    return pharmacy


def by_public_id(session: Session, public_id: str, *, lock: bool = False) -> Pharmacy:
    statement = select(Pharmacy).where(Pharmacy.public_id == public_id)
    if lock:
        statement = statement.with_for_update()
    pharmacy = session.scalar(statement)
    if pharmacy is None:
        raise NotFound("Pharmacy not found.", code="PHARMACY_NOT_FOUND")
    return pharmacy


def history(session: Session, pharmacy: Pharmacy) -> list[PharmacyStatusHistory]:
    return list(
        session.scalars(
            select(PharmacyStatusHistory)
            .where(PharmacyStatusHistory.pharmacy_id == pharmacy.id)
            .order_by(PharmacyStatusHistory.id)
        ).all()
    )


def _save_changes(session: Session) -> None:
    try:
        session.flush()
    except IntegrityError as exc:
        if is_duplicate_key(exc, "uq_pharmacies_owner_user_ref"):
            raise Conflict("A pharmacy profile already exists for this account.", code="PHARMACY_PROFILE_EXISTS") from exc
        if is_duplicate_key(exc, "uq_pharmacies_license_key"):
            raise Conflict(
                "Another pharmacy is already registered with this license number.",
                code="PHARMACY_LICENSE_EXISTS",
            ) from exc
        raise


def _add_history(
    session: Session,
    pharmacy: Pharmacy,
    *,
    from_status: str | None,
    to_status: str,
    reason: str | None,
    principal: Principal | None,
) -> None:
    actor = actor_of(principal)
    session.add(
        PharmacyStatusHistory(
            pharmacy_id=pharmacy.id,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            actor_ref=actor["ref"],
            actor_role=actor["role"],
            changed_at=pharmacy.status_changed_at,
        )
    )


def create_profile(session: Session, principal: Principal, values: dict[str, Any]) -> Pharmacy:
    now = utc_now()
    pharmacy = Pharmacy(
        owner_user_ref=principal.user_ref,
        license_number=temporary_number(),
        status=PENDING_APPROVAL,
        status_changed_at=now,
        **values,
    )
    session.add(pharmacy)
    _save_changes(session)
    pharmacy.license_number = system_number(PHARMACY_NUMBER_PREFIX, pharmacy.id)
    _save_changes(session)
    _add_history(session, pharmacy, from_status=None, to_status=PENDING_APPROVAL, reason=None, principal=principal)
    record_event(
        session,
        OutboxEvent,
        event_type="PharmacyRegistered",
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "owner_user_ref": pharmacy.owner_user_ref,
            "name": pharmacy.name,
            "status": pharmacy.status,
            "actor": actor_of(principal),
        },
        occurred_at=now,
    )
    return pharmacy


def update_profile(session: Session, principal: Principal, changes: dict[str, Any]) -> Pharmacy:
    pharmacy = own_pharmacy(session, principal, lock=True)
    changed = [key for key, value in changes.items() if getattr(pharmacy, key) != value]
    for key in changed:
        setattr(pharmacy, key, changes[key])
    if not changed:
        return pharmacy
    _save_changes(session)
    record_event(
        session,
        OutboxEvent,
        event_type="PharmacyProfileUpdated",
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "owner_user_ref": pharmacy.owner_user_ref,
            "changed_fields": changed,
            "actor": actor_of(principal),
        },
    )
    return pharmacy


def review_token_of(session: Session, pharmacy: Pharmacy) -> str:
    rows = session.execute(
        select(PharmacyDocument.public_id, PharmacyDocument.document_type, PharmacyDocument.sha256)
        .where(PharmacyDocument.pharmacy_id == pharmacy.id)
        .order_by(PharmacyDocument.public_id)
    ).all()
    material = "\n".join(
        [pharmacy.public_id, pharmacy.name, pharmacy.license_number]
        + [f"{doc_id}:{doc_type}:{digest}" for doc_id, doc_type, digest in rows]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def change_status(
    session: Session,
    pharmacy: Pharmacy,
    *,
    action: str,
    reason: str | None,
    principal: Principal,
    review_token: str | None = None,
) -> Pharmacy:
    from_status, to_status, _, _ = TRANSITIONS[action]
    if pharmacy.status != from_status:
        raise Conflict(
            f"Cannot {action} a pharmacy whose status is {pharmacy.status}.",
            code="PHARMACY_STATUS_CONFLICT",
            details={"status": pharmacy.status, "action": action},
        )

    if action == "approve":
        if review_token != review_token_of(session, pharmacy):
            raise Conflict(
                "The pharmacy profile or its documents changed since you opened it. Review it again.",
                code="PHARMACY_CHANGED_SINCE_REVIEW",
            )
        has_license = session.scalar(
            select(func.count())
            .select_from(PharmacyDocument)
            .where(
                PharmacyDocument.pharmacy_id == pharmacy.id,
                PharmacyDocument.document_type == "PHARMACY_LICENSE",
            )
        )
        if not has_license:
            raise Conflict(
                "A pharmacy license document must be uploaded before approval.",
                code="PHARMACY_LICENSE_DOCUMENT_REQUIRED",
            )

    now = utc_now()
    pharmacy.status = to_status
    pharmacy.status_reason = reason if to_status in (REJECTED, SUSPENDED) else None
    pharmacy.status_changed_at = now
    _save_changes(session)
    _add_history(session, pharmacy, from_status=from_status, to_status=to_status, reason=reason, principal=principal)
    record_event(
        session,
        OutboxEvent,
        event_type="PharmacyStatusChanged",
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "owner_user_ref": pharmacy.owner_user_ref,
            "name": pharmacy.name,
            "action": action,
            "from_status": from_status,
            "to_status": to_status,
            "reason": reason,
            "actor": actor_of(principal),
        },
        occurred_at=now,
    )
