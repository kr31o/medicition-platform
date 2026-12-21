from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import medication_catalog
from app.config import settings
from app.models import ACTIVE, InventoryItem, Pharmacy, database

MAX_OFFERS = 2000
_MEDICATION_PUBLIC_FIELDS = (
    "id", "brand_name", "generic_name", "strength", "dosage_form", "category", "manufacturer", "pack_size", "pack_unit", "description",
)


def public_medication(medication: dict) -> dict:
    return {field: medication.get(field) for field in _MEDICATION_PUBLIC_FIELDS}


def available_at(session: Session, medication_ref: str, *, limit: int = 3) -> list[str]:
    return list(
        session.scalars(
            select(Pharmacy.name)
            .join(InventoryItem, InventoryItem.pharmacy_ref == Pharmacy.public_id)
            .where(
                InventoryItem.medication_ref == medication_ref,
                InventoryItem.is_available.is_(True),
                InventoryItem.quantity > 0,
                Pharmacy.status == ACTIVE,
            )
            .order_by(Pharmacy.name)
            .limit(limit)
        ).all()
    )


def offers(
    session: Session,
    *,
    pharmacy_ref: str,
    query: str | None,
    category: str | None,
    limit: int,
    offset: int,
    medication_refs: list[str] | None = None,
) -> dict[str, Any]:
    conditions = [InventoryItem.pharmacy_ref == pharmacy_ref, InventoryItem.is_available.is_(True), InventoryItem.quantity > 0]
    if medication_refs is not None:
        conditions.append(InventoryItem.medication_ref.in_(medication_refs))
    rows = session.scalars(
        select(InventoryItem)
        .where(*conditions)
        .order_by(InventoryItem.id)
        .limit(MAX_OFFERS)
    ).all()
    medications = medication_catalog.medication_info_all([row.medication_ref for row in rows])

    listed = []
    for row in rows:
        medication = medications.get(row.medication_ref)
        if medication is None or not medication.get("is_active"):
            continue
        listed.append((medication, row))

    if query:
        needle = query.casefold()
        listed = [
            (medication, row)
            for medication, row in listed
            if needle in medication["brand_name"].casefold()
            or needle in medication["generic_name"].casefold()
            or needle in (medication.get("manufacturer") or "").casefold()
        ]
    categories: dict[str, int] = {}
    for medication, _ in listed:
        categories[medication["category"]] = categories.get(medication["category"], 0) + 1
    if category:
        listed = [(medication, row) for medication, row in listed if medication["category"] == category]

    listed.sort(key=lambda pair: (pair[0]["brand_name"].casefold(), pair[0]["strength"], pair[0]["id"]))
    currency = settings().currency
    return {
        "items": [
            {
                "medication": public_medication(medication),
                "unit_price": row.unit_price,
                "currency": currency,
            }
            for medication, row in listed[offset : offset + limit]
        ],
        "total": len(listed),
        "categories": categories,
    }

def alternatives_here(pharmacy_ref: str, query: str, *, exclude: set[str]) -> list[dict]:
    groups, ids = medication_catalog.query_alternatives({"q": query})
    if not ids:
        return []
    with database.transaction() as session:
        listed = offers(
            session, pharmacy_ref=pharmacy_ref, query=None, category=None, medication_refs=ids[:100], limit=100, offset=0
        )
    offered = {offer["medication"]["id"]: offer for offer in listed["items"]}
    return medication_catalog.group_alternatives(groups, offered, exclude, "offers")


def quote(session: Session, *, pharmacy_ref: str, items: list[tuple[str, int]]) -> list[dict[str, Any]]:
    refs = [medication_ref for medication_ref, _ in items]
    rows = {
        row.medication_ref: row
        for row in session.scalars(
            select(InventoryItem).where(
                InventoryItem.pharmacy_ref == pharmacy_ref, InventoryItem.medication_ref.in_(refs)
            )
        ).all()
    }
    result = []
    for medication_ref, quantity in items:
        row = rows.get(medication_ref)
        offered = row is not None and row.is_available
        result.append(
            {
                "medication_id": medication_ref,
                "offered": offered,
                "in_stock": offered and row.quantity >= quantity,
                "unit_price": row.unit_price if offered else None,
                "currency": settings().currency,
            }
        )
    return result
