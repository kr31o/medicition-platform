from flask import Blueprint, request

from app import catalog, stock
from app.models import CATEGORIES, database
from medplat.internal import require_internal
from medplat.validation import Fields, json_body
from medplat.web import created, ok

internal = Blueprint("medications_internal", __name__, url_prefix="/internal/v1/medications")
stock_internal = Blueprint("stock_internal", __name__, url_prefix="/internal/v1/stock")


def _medication_ids(fields: Fields, key: str, *, max_items: int, required: bool = True) -> list[str]:
    ids = []
    for index, raw in enumerate(fields.items(key, required=required, max_items=max_items) or []):
        child = Fields({"id": raw}, prefix=f"{key}[{index}].")
        value = child.uuid("id")
        fields.absorb(child)
        if value:
            ids.append(value)
    return ids


@internal.post("/lookup")
@require_internal
def lookup_medications():
    fields = Fields(json_body(), allowed=("ids",))
    ids = _medication_ids(fields, "ids", max_items=100)
    fields.raise_if_invalid()

    with database.transaction() as session:
        found = catalog.lookup(session, ids)
    return ok({"items": [catalog.to_view(m, include_status=True) for m in found]})


_ALTERNATIVES_FOR_TEXT = 5


@internal.post("/alternatives")
@require_internal
def internal_alternatives():
    fields = Fields(json_body(), allowed=("medication_id", "medication_ids", "q"))
    medication_id = fields.uuid("medication_id", required=False)
    query = fields.string("q", required=False, max_len=100)
    ids = _medication_ids(fields, "medication_ids", required=False, max_items=20)
    if sum(map(bool, (medication_id, query, ids))) != 1 and not fields.errors:
        fields.errors["medication_id"] = "Provide exactly one of medication_id, medication_ids or q."
    fields.raise_if_invalid()

    if ids:
        with database.transaction() as session:
            matched = [m for m in catalog.lookup(session, ids) if m.is_active]
            found = catalog.alternatives_of(session, matched)
        order = {ref: index for index, ref in enumerate(ids)}
        matched.sort(key=lambda m: order[m.public_id])
        return _alternatives_response(matched, found)
    if medication_id:
        medication, found = catalog.alternatives(medication_id, include_inactive=False)
        return _alternatives_response([medication], {medication.public_id: found})
    matched, _ = catalog.search_medications(
        query=query, dosage_form=None, category=None, include_inactive=False, limit=_ALTERNATIVES_FOR_TEXT, offset=0
    )
    with database.transaction() as session:
        found = catalog.alternatives_of(session, matched)
    return _alternatives_response(matched, found)


def _alternatives_response(medications, alternatives):
    items = [
        {
            "medication": catalog.to_view(med),
            "alternatives": [catalog.to_view(alt) for alt in alternatives[med.public_id]],
        }
        for med in medications
    ]
    return ok({"items": items})


@internal.post("/search-ids")
@require_internal
def search_ids():
    fields = Fields(json_body(), allowed=("q", "category", "limit", "active_only"))
    query = fields.string("q", required=False, max_len=100)
    category = fields.choice("category", CATEGORIES, required=False)
    limit = fields.integer("limit", required=False, minimum=1, maximum=500, default=500)
    active_only = fields.boolean("active_only", required=False, default=False)
    if not query and not category and not fields.errors:
        fields.errors["q"] = "Provide q or category."
    fields.raise_if_invalid()
    items, _ = catalog.search_medications(
        query=query, dosage_form=None, category=category, include_inactive=not active_only, limit=limit, offset=0
    )
    return ok({"ids": [m.public_id for m in items]})


@stock_internal.post("/supplies")
@require_internal
def reserve_supply():
    headers = Fields({"Idempotency-Key": request.headers.get("Idempotency-Key")})
    supply_ref = headers.uuid("Idempotency-Key")
    fields = Fields(json_body(), allowed=("pharmacy_id", "pharmacy_name", "items"))
    fields.errors.update(headers.errors)
    pharmacy_ref = fields.uuid("pharmacy_id")
    pharmacy_name = fields.string("pharmacy_name", max_len=150)
    lines: list[stock.SupplyLine] = []
    seen: set[str] = set()
    for index, raw in enumerate(fields.items("items", max_items=100)):
        child = fields.nested(f"items[{index}]", raw, allowed=("medication_id", "quantity"))
        if child is None:
            continue
        medication = child.uuid("medication_id")
        quantity = child.integer("quantity", minimum=1, maximum=stock.MAX_STOCK)
        fields.absorb(child)
        if medication and medication in seen:
            fields.errors[f"items[{index}].medication_id"] = "Duplicate medication in items."
        elif medication and quantity:
            seen.add(medication)
            lines.append(stock.SupplyLine(medication, quantity))
    fields.raise_if_invalid()
    result, replayed = stock.reserve(supply_ref=supply_ref, pharmacy_ref=pharmacy_ref, pharmacy_name=pharmacy_name, lines=lines)
    return ok(result) if replayed else created(result)


@stock_internal.post("/supplies/<uuid:supply_id>/confirm")
@require_internal
def confirm_supply(supply_id):
    return ok(stock.confirm(str(supply_id)))


@stock_internal.post("/supplies/<uuid:supply_id>/return")
@require_internal
def return_supply(supply_id):
    fields = Fields(json_body(), allowed=("reason",))
    reason = fields.string("reason", max_len=255)
    fields.raise_if_invalid()
    return ok(stock.return_supply(str(supply_id), reason=reason))
