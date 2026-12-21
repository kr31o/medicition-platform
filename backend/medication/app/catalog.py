from __future__ import annotations

from typing import Any

from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import stock
from app.models import database, Medication, OutboxEvent
from medplat.db import is_duplicate_key
from medplat.web import Conflict, NotFound
from medplat.util import plain_decimal
from medplat.events import record_event
from medplat.security import Principal, actor_of

CREATE_FIELDS = (
    "brand_name",
    "generic_name",
    "strength",
    "dosage_form",
    "category",
    "manufacturer",
    "pack_size",
    "pack_unit",
    "description",
    "stock_quantity",
    "low_stock_threshold",
)
EDITABLE_FIELDS = (*(field for field in CREATE_FIELDS if field != "stock_quantity"), "is_active")


def to_view(medication: Medication, *, include_status: bool = False, include_stock: bool = False) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": medication.public_id,
        "brand_name": medication.brand_name,
        "generic_name": medication.generic_name,
        "strength": medication.strength,
        "dosage_form": medication.dosage_form,
        "category": medication.category,
        "manufacturer": medication.manufacturer,
        "pack_size": plain_decimal(medication.pack_size),
        "pack_unit": medication.pack_unit,
        "description": medication.description,
    }
    if include_status:
        view["is_active"] = medication.is_active
        view["created_at"] = medication.created_at
        view["updated_at"] = medication.updated_at
    if include_stock:
        view.update(stock.stock_view(medication))
    return view


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_medications(
    *,
    query: str | None,
    dosage_form: str | None,
    include_inactive: bool,
    limit: int,
    offset: int,
    category: str | None = None,
    status: str | None = None,
    low_stock: bool = False,
) -> tuple[list[Medication], int]:
    conditions = []
    if not include_inactive:
        conditions.append(Medication.is_active.is_(True))
    if status == "ACTIVE":
        conditions.append(Medication.is_active.is_(True))
    elif status == "INACTIVE":
        conditions.append(Medication.is_active.is_(False))
    if low_stock:
        conditions.append(Medication.stock_quantity <= Medication.low_stock_threshold)
    if dosage_form:
        conditions.append(Medication.dosage_form == dosage_form)
    if category:
        conditions.append(Medication.category == category)

    order = [Medication.brand_name, Medication.strength]
    if query:
        term = _escape_like(query)
        contains = f"%{term}%"
        conditions.append(
            or_(
                Medication.brand_name.like(contains, escape="\\"),
                Medication.generic_name.like(contains, escape="\\"),
                Medication.manufacturer.like(contains, escape="\\"),
            )
        )
        starts = case(
            (
                or_(
                    Medication.brand_name.like(f"{term}%", escape="\\"),
                    Medication.generic_name.like(f"{term}%", escape="\\"),
                ),
                0,
            ),
            else_=1,
        )
        order.insert(0, starts)

    with database.transaction() as session:
        total = session.scalar(select(func.count()).select_from(Medication).where(*conditions)) or 0
        items = session.scalars(
            select(Medication).where(*conditions).order_by(*order, Medication.id).limit(limit).offset(offset)
        ).all()
    return list(items), int(total)


def admin_summary() -> dict[str, int]:
    with database.transaction() as session:
        total = session.scalar(select(func.count()).select_from(Medication)) or 0
        active = session.scalar(select(func.count()).select_from(Medication).where(Medication.is_active.is_(True))) or 0
        low = session.scalar(
            select(func.count()).select_from(Medication).where(Medication.stock_quantity <= Medication.low_stock_threshold)
        ) or 0
    return {"all": int(total), "active": int(active), "inactive": int(total - active), "low_stock": int(low)}


def category_counts() -> dict[str, int]:
    with database.transaction() as session:
        rows = session.execute(
            select(Medication.category, func.count()).where(Medication.is_active.is_(True)).group_by(Medication.category)
        ).all()
    return {category: int(count) for category, count in rows}


def get_medication_by_id(public_id: str, *, include_inactive: bool) -> Medication:
    with database.transaction() as session:
        medication = session.scalar(select(Medication).where(Medication.public_id == public_id))
    if medication is None or (not medication.is_active and not include_inactive):
        raise NotFound("Medication not found.", code="MEDICATION_NOT_FOUND")
    return medication


def alternatives_of(session: Session, medications: list[Medication]) -> dict[str, list[Medication]]:
    keys = {m.composition_key for m in medications}
    if not keys:
        return {}
    rows = session.scalars(
        select(Medication)
        .where(Medication.is_active.is_(True), Medication.composition_key.in_(keys))
        .order_by(Medication.brand_name, Medication.strength, Medication.id)
    ).all()
    return {
        m.public_id: [row for row in rows if row.composition_key == m.composition_key and row.id != m.id]
        for m in medications
    }


def alternatives(public_id: str, *, include_inactive: bool) -> tuple[Medication, list[Medication]]:
    medication = get_medication_by_id(public_id, include_inactive=include_inactive)
    with database.transaction() as session:
        found = alternatives_of(session, [medication])
    return medication, found[medication.public_id]


def _duplicate() -> Conflict:
    return Conflict(
        "A medication with the same brand name, strength and dosage form already exists.",
        code="MEDICATION_ALREADY_EXISTS",
    )


def create_medication(data: dict[str, Any], principal: Principal) -> Medication:
    medication = Medication(**data)
    try:
        with database.transaction() as session:
            session.add(medication)
            session.flush()
            session.refresh(medication)
            if medication.stock_quantity:
                stock.record_initial(session, medication, medication.stock_quantity, actor=actor_of(principal))
            record_event(
                session,
                OutboxEvent,
                event_type="MedicationCreated",
                aggregate_type="MEDICATION",
                aggregate_id=medication.public_id,
                payload={
                    "medication_ref": medication.public_id,
                    "brand_name": medication.brand_name,
                    "generic_name": medication.generic_name,
                    "strength": medication.strength,
                    "dosage_form": medication.dosage_form,
                    "actor": actor_of(principal),
                },
            )
    except IntegrityError as exc:
        if is_duplicate_key(exc, "uq_medications_identity"):
            raise _duplicate() from exc
        raise
    return get_medication_by_id(medication.public_id, include_inactive=True)


def update_medication(public_id: str, changes: dict[str, Any], principal: Principal) -> Medication:
    try:
        with database.transaction() as session:
            medication = session.scalar(
                select(Medication).where(Medication.public_id == public_id).with_for_update()
            )
            if medication is None:
                raise NotFound("Medication not found.", code="MEDICATION_NOT_FOUND")

            changed = [field for field, value in changes.items() if getattr(medication, field) != value]
            threshold_before = medication.low_stock_threshold
            for field in changed:
                setattr(medication, field, changes[field])

            if changed:
                session.flush()
                if "low_stock_threshold" in changed:
                    stock.threshold_changed(session, medication, before=threshold_before)
                record_event(
                    session,
                    OutboxEvent,
                    event_type="MedicationUpdated",
                    aggregate_type="MEDICATION",
                    aggregate_id=medication.public_id,
                    payload={
                        "medication_ref": medication.public_id,
                        "changed_fields": changed,
                        "is_active": medication.is_active,
                        "actor": actor_of(principal),
                    },
                )
    except IntegrityError as exc:
        if is_duplicate_key(exc, "uq_medications_identity"):
            raise _duplicate() from exc
        raise
    return get_medication_by_id(public_id, include_inactive=True)


def lookup(session: Session, public_ids: list[str]) -> list[Medication]:
    if not public_ids:
        return []
    return list(session.scalars(select(Medication).where(Medication.public_id.in_(public_ids))).all())
