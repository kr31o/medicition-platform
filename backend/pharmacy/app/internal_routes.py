from flask import Blueprint, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import pharmacies, pharmacy_offers, stock_deductions, stock_supplies
from app.models import Pharmacy, database
from medplat.internal import require_internal
from medplat.validation import Fields, json_body
from medplat.web import NotFound, created, ok

pharmacies_api = Blueprint("pharmacy_internal", __name__, url_prefix="/internal/v1/pharmacies")
supplies_api = Blueprint("inventory_supplies_internal", __name__, url_prefix="/internal/v1/inventory")
orders_api = Blueprint("inventory_internal", __name__, url_prefix="/internal/v1")


@pharmacies_api.get("/by-owner/<uuid:user_ref>")
@require_internal
def by_owner(user_ref):
    with database.transaction() as session:
        pharmacy = pharmacies.by_owner(session, str(user_ref))
    if pharmacy is None:
        raise NotFound("No pharmacy for this user.", code="PHARMACY_PROFILE_NOT_FOUND")
    return ok({"id": pharmacy.public_id, "status": pharmacy.status, "name": pharmacy.name})


@pharmacies_api.post("/lookup")
@require_internal
def lookup():
    fields = Fields(json_body(), allowed=("ids",))
    raw = fields.items("ids", max_items=100)
    ids = []
    for index, value in enumerate(raw):
        child = Fields({"id": value}, prefix=f"ids[{index}].")
        parsed = child.uuid("id")
        fields.absorb(child)
        if parsed:
            ids.append(parsed)
    fields.raise_if_invalid()

    with database.transaction() as session:
        rows = session.scalars(select(Pharmacy).where(Pharmacy.public_id.in_(ids))).all() if ids else []
    return ok(
        {
            "items": [
                {**pharmacies.public_view(p), "status": p.status, "owner_user_ref": p.owner_user_ref}
                for p in rows
            ]
        }
    )


@supplies_api.post("/supplies/status")
@require_internal
def supplies_status():
    fields = Fields(json_body(), allowed=("refs",))
    refs: list[str] = []
    for index, raw in enumerate(fields.items("refs", max_items=200)):
        child = Fields({"ref": raw}, prefix=f"refs[{index}].")
        value = child.uuid("ref")
        fields.absorb(child)
        if value:
            refs.append(value)
    fields.raise_if_invalid()
    with database.transaction() as session:
        return ok({"items": stock_supplies.supplies_status(session, refs)})


@supplies_api.post("/availability")
@require_internal
def availability_anywhere():
    fields = Fields(json_body(), allowed=("medication_id",))
    medication_ref = fields.uuid("medication_id")
    fields.raise_if_invalid()
    with database.transaction() as session:
        names = pharmacy_offers.available_at(session, medication_ref, limit=3)
    return ok({"available": bool(names), "pharmacies": names})


def _lines(fields: Fields, *, max_items: int = 20) -> list[tuple[str, int]]:
    lines: list[tuple[str, int]] = []
    seen: set[str] = set()
    for index, raw in enumerate(fields.items("items", max_items=max_items)):
        child = fields.nested(f"items[{index}]", raw, allowed=("medication_id", "quantity"))
        if child is None:
            continue
        medication = child.uuid("medication_id")
        quantity = child.integer("quantity", minimum=1, maximum=1000)
        fields.absorb(child)
        if medication and medication in seen:
            fields.errors[f"items[{index}].medication_id"] = "Duplicate medication in items."
        elif medication and quantity:
            seen.add(medication)
            lines.append((medication, quantity))
    return lines


def _retry_duplicate(attempt):
    try:
        return attempt()
    except IntegrityError as exc:
        if not stock_deductions.is_duplicate_deduction(exc):
            raise
        return attempt()


@orders_api.post("/quotes")
@require_internal
def quotes():
    fields = Fields(json_body(), allowed=("pharmacy_id", "items"))
    pharmacy_ref = fields.uuid("pharmacy_id")
    lines = _lines(fields)
    fields.raise_if_invalid()
    with database.transaction() as session:
        return ok({"items": pharmacy_offers.quote(session, pharmacy_ref=pharmacy_ref, items=lines)})


@orders_api.post("/deductions")
@require_internal
def deduct():
    headers = Fields({"Idempotency-Key": request.headers.get("Idempotency-Key")})
    deduction_ref = headers.uuid("Idempotency-Key")
    fields = Fields(json_body(), allowed=("pharmacy_id", "order_id", "owner_user_ref", "actor_ref", "items"))
    fields.errors.update(headers.errors)
    pharmacy_ref = fields.uuid("pharmacy_id")
    order_ref = fields.uuid("order_id")
    owner_user_ref = fields.uuid("owner_user_ref", required=False)
    actor_ref = fields.uuid("actor_ref", required=False)
    lines = [stock_deductions.DeductionLine(ref, qty) for ref, qty in _lines(fields)]
    fields.raise_if_invalid()
    actor = {"ref": actor_ref, "role": "PHARMACY" if actor_ref else "SYSTEM"}

    def attempt():
        with database.transaction() as session:
            return stock_deductions.deduct(
                session,
                deduction_ref=deduction_ref,
                pharmacy_ref=pharmacy_ref,
                order_ref=order_ref,
                owner_user_ref=owner_user_ref,
                lines=lines,
                actor=actor,
            )

    result = _retry_duplicate(attempt)
    return ok(result) if result["replayed"] else created(result)


@orders_api.post("/deductions/<uuid:deduction_id>/reverse")
@require_internal
def reverse(deduction_id):
    fields = Fields(json_body(), allowed=("reason",))
    reason = fields.string("reason", max_len=255)
    fields.raise_if_invalid()

    def attempt():
        with database.transaction() as session:
            return stock_deductions.reverse(session, deduction_ref=str(deduction_id), reason=reason, actor={"ref": None, "role": "SYSTEM"})

    return ok(_retry_duplicate(attempt))
