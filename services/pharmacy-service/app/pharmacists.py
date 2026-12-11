"""صيادلة الصيدلية (FR-PHARM-06). كل عملية محصورة بصيدلية صاحب الـ token."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    OutboxEvent,
    Pharmacist,
    PHARMACIST_NUMBER_PREFIX,
    Pharmacy,
    system_number,
    temporary_number,
)
from medplat.db import is_duplicate_key
from medplat.web import Conflict, NotFound
from medplat.events import record_event
from medplat.security import Principal, actor_of

# رقم مزاولة المهنة ليس بينها: يولّده النظام عند إضافة الصيدلي ولا يقبله من العميل.
FIELDS = ("full_name", "phone")


def view(pharmacist: Pharmacist) -> dict[str, Any]:
    return {
        "id": pharmacist.public_id,
        "full_name": pharmacist.full_name,
        "license_number": pharmacist.license_number,
        "phone": pharmacist.phone,
        "is_active": pharmacist.is_active,
        "created_at": pharmacist.created_at,
        "updated_at": pharmacist.updated_at,
    }


def _duplicate(exc: IntegrityError) -> Conflict | None:
    if is_duplicate_key(exc, "uq_pharmacists_pharmacy_license"):
        return Conflict(
            "A pharmacist with this license number is already registered in your pharmacy.",
            code="PHARMACIST_ALREADY_EXISTS",
        )
    return None


def list_for(session: Session, pharmacy: Pharmacy, *, include_inactive: bool) -> list[Pharmacist]:
    statement = select(Pharmacist).where(Pharmacist.pharmacy_id == pharmacy.id)
    if not include_inactive:
        statement = statement.where(Pharmacist.is_active.is_(True))
    return list(session.scalars(statement.order_by(Pharmacist.full_name, Pharmacist.id)).all())


def get_for(session: Session, pharmacy: Pharmacy, public_id: str, *, lock: bool = False) -> Pharmacist:
    statement = select(Pharmacist).where(
        Pharmacist.pharmacy_id == pharmacy.id, Pharmacist.public_id == public_id
    )
    if lock:
        statement = statement.with_for_update()
    pharmacist = session.scalar(statement)
    if pharmacist is None:
        raise NotFound("Pharmacist not found.", code="PHARMACIST_NOT_FOUND")
    return pharmacist


def _event(session: Session, pharmacy: Pharmacy, pharmacist: Pharmacist, event_type: str, principal: Principal, changed: list[str]) -> None:
    record_event(
        session,
        OutboxEvent,
        event_type=event_type,
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "pharmacist_ref": pharmacist.public_id,
            "changed_fields": changed,
            "is_active": pharmacist.is_active,
            "actor": actor_of(principal),
        },
    )


def add(session: Session, pharmacy: Pharmacy, values: dict[str, Any], principal: Principal) -> Pharmacist:
    pharmacist = Pharmacist(pharmacy_id=pharmacy.id, license_number=temporary_number(), **values)
    session.add(pharmacist)
    try:
        session.flush()
        pharmacist.license_number = system_number(PHARMACIST_NUMBER_PREFIX, pharmacist.id)
        session.flush()
    except IntegrityError as exc:
        conflict = _duplicate(exc)
        if conflict:
            raise conflict from exc
        raise
    _event(session, pharmacy, pharmacist, "PharmacistAdded", principal, sorted(values))
    return pharmacist


def update(
    session: Session, pharmacy: Pharmacy, public_id: str, changes: dict[str, Any], principal: Principal
) -> Pharmacist:
    pharmacist = get_for(session, pharmacy, public_id, lock=True)
    changed = [key for key, value in changes.items() if getattr(pharmacist, key) != value]
    for key in changed:
        setattr(pharmacist, key, changes[key])
    if changed:
        try:
            session.flush()
        except IntegrityError as exc:
            conflict = _duplicate(exc)
            if conflict:
                raise conflict from exc
            raise
        _event(session, pharmacy, pharmacist, "PharmacistUpdated", principal, changed)
    return pharmacist
