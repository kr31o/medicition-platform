from __future__ import annotations

from collections import Counter
from decimal import Decimal

from flask import Blueprint, request

from app import medication_catalog, pharmacies, stock, stock_supplies
from app.config import settings
from app.models import ACTIVE, ADJUSTMENT, RESTOCK, database
from medplat.security import Principal, current_principal, require_auth
from medplat.validation import Fields, json_body, page_params
from medplat.web import Conflict, Forbidden, ValidationFailed, created, ok, page

owner = Blueprint("inventory", __name__, url_prefix="/api/v1/inventory")

_MAX_PRICE = Decimal("99999.99")
_ITEM_FIELDS = ("medication_id", "quantity", "unit_price", "low_stock_threshold", "is_available")
_BULK_MAX = 50


def _active_pharmacy():
    with database.transaction() as session:
        pharmacy = pharmacies.by_owner(session, current_principal().user_ref)
    if pharmacy is None:
        raise Forbidden("Complete your pharmacy profile first.", code="PHARMACY_PROFILE_REQUIRED")
    if pharmacy.status != ACTIVE:
        raise Forbidden(
            "The pharmacy is not active. It must be approved by an administrator.",
            code="PHARMACY_NOT_ACTIVE",
            details={"status": pharmacy.status},
        )
    return pharmacy


def _shortage_details(exc: stock_supplies.AdminStockShortage, index_of: dict[str, str]) -> stock_supplies.AdminStockShortage:
    available = exc.details.get("available") or {}
    details = {index_of.get(ref, "quantity"): f"Administration stock available: {count}" for ref, count in available.items()}
    details["available"] = next(iter(available.values())) if len(index_of) == 1 and len(available) == 1 else available
    return stock_supplies.AdminStockShortage(exc.message, details=details)


@owner.get("")
@require_auth("PHARMACY")
def list_inventory():
    fields = Fields(request.args, allowed=("q", "category", "low_stock", "with_alternatives", "limit", "offset"))
    query = fields.string("q", required=False, max_len=100)
    category = fields.string("category", required=False, max_len=24)
    low_stock = fields.boolean("low_stock", required=False, default=False)
    with_alternatives = fields.boolean("with_alternatives", required=False, default=False)
    fields.raise_if_invalid()
    limit, offset = page_params()
    pharmacy_ref = _active_pharmacy().public_id

    medication_refs = None
    if query or category:
        medication_refs = medication_catalog.search_ids(query, category, active_only=False)

    with database.transaction() as session:
        rows, total = stock.list_inventory_items(
            session, pharmacy_ref, medication_refs=medication_refs, low_stock=bool(low_stock), limit=limit, offset=offset
        )
    medications = medication_catalog.medication_info([row.medication_ref for row in rows])
    views = [stock.item_view(row, medications) for row in rows]
    extra = None
    if with_alternatives and query:
        shown = {item["medication_id"] for item in views}
        extra = {"alternatives": _alternatives_in_stock(pharmacy_ref, query, shown)}
    return page(views, total=total, limit=limit, offset=offset, extra_meta=extra)


def _alternatives_in_stock(pharmacy_ref: str, query: str, shown: set[str]) -> list[dict]:
    groups, refs = medication_catalog.query_alternatives({"q": query})
    if not refs:
        return []
    with database.transaction() as session:
        rows, _ = stock.list_inventory_items(session, pharmacy_ref, medication_refs=refs, low_stock=False, limit=200, offset=0)
    medications = medication_catalog.medication_info([row.medication_ref for row in rows])
    by_ref = {row.medication_ref: stock.item_view(row, medications) for row in rows}
    return medication_catalog.group_alternatives(groups, by_ref, shown, "items")


def _new_item(fields: Fields) -> dict:
    return {
        "medication_ref": fields.uuid("medication_id"),
        "quantity": fields.integer("quantity", minimum=0, maximum=stock.MAX_QUANTITY),
        "unit_price": fields.decimal("unit_price", minimum=Decimal("0"), maximum=_MAX_PRICE),
        "low_stock_threshold": fields.integer(
            "low_stock_threshold", required=False, minimum=0, maximum=100_000,
            default=settings().default_low_stock_threshold,
        ),
        "is_available": fields.boolean("is_available", required=False, default=True),
    }


def _inactive(batch: list[dict], medications: dict, field: str) -> dict[str, str]:
    return {
        field.format(index=index): "Medication is not in the active catalog."
        for index, values in enumerate(batch)
        if not medications.get(values["medication_ref"], {}).get("is_active")
    }


def _not_stocked_yet(pharmacy_ref: str, refs: list[str], field: str) -> None:
    with database.transaction() as session:
        rows, _ = stock.list_inventory_items(session, pharmacy_ref, medication_refs=refs, low_stock=False, limit=len(refs), offset=0)
    existing = {row.medication_ref for row in rows}
    if existing:
        raise Conflict(
            "This medication is already in your inventory. Use a restock movement instead.",
            code="INVENTORY_ITEM_EXISTS",
            details={field.format(index=index): "Already in your inventory." for index, ref in enumerate(refs) if ref in existing},
        )


def _save_items(batch: list[dict], principal: Principal, *, bulk: bool) -> list[dict]:
    refs = [values["medication_ref"] for values in batch]
    field = "items[{index}].medication_id" if bulk else "medication_id"
    pharmacy_ref = _active_pharmacy().public_id
    medications = medication_catalog.medication_info(refs, strict=True)
    inactive = _inactive(batch, medications, field)
    if inactive:
        raise ValidationFailed("Request validation failed.", details=inactive)
    _not_stocked_yet(pharmacy_ref, refs, field)

    pharmacy = _active_pharmacy()
    lines = [(values["medication_ref"], values["quantity"]) for values in batch]
    try:
        with stock_supplies.from_admin_stock(pharmacy_ref, pharmacy.name, lines) as supply_ref:
            with database.transaction() as session:
                items = []
                for index, values in enumerate(batch):
                    try:
                        item = stock.create_inventory_item(
                            session,
                            pharmacy_ref=pharmacy_ref,
                            values=values,
                            principal=principal,
                            supply_ref=supply_ref,
                        )
                    except Conflict as exc:
                        if not bulk:
                            raise
                        details = {field.format(index=index): "Already in your inventory."}
                        raise Conflict(exc.message, code=exc.code, details=details) from exc
                    items.append(item)
                for item in items:
                    session.refresh(item)
                return [stock.item_view(item, medications) for item in items]
    except stock_supplies.AdminStockShortage as exc:
        fields = {ref: f"items[{index}].quantity" if bulk else "quantity" for index, ref in enumerate(refs)}
        raise _shortage_details(exc, fields) from exc


@owner.post("")
@require_auth("PHARMACY")
def create_inventory_item():
    principal = current_principal()
    fields = Fields(json_body(), allowed=_ITEM_FIELDS)
    values = _new_item(fields)
    fields.raise_if_invalid()
    return created(_save_items([values], principal, bulk=False)[0])


@owner.post("/bulk")
@require_auth("PHARMACY")
def create_items():
    principal = current_principal()
    fields = Fields(json_body(), allowed=("items",))
    batch = []
    for index, raw in enumerate(fields.items("items", max_items=_BULK_MAX)):
        child = fields.nested(f"items[{index}]", raw, allowed=_ITEM_FIELDS)
        if child is not None:
            batch.append(_new_item(child))
            fields.absorb(child)
    refs = [values["medication_ref"] for values in batch]
    counts = Counter(refs)
    for index, ref in enumerate(refs):
        if ref and counts[ref] > 1:
            fields.errors.setdefault(f"items[{index}].medication_id", "Listed more than once.")
    fields.raise_if_invalid()
    return created({"items": _save_items(batch, principal, bulk=True)})


@owner.get("/<uuid:item_id>")
@require_auth("PHARMACY")
def get_inventory_item(item_id):
    pharmacy_ref = _active_pharmacy().public_id
    with database.transaction() as session:
        item = stock.get_inventory_item(session, pharmacy_ref, str(item_id))
    return ok(stock.item_view(item, medication_catalog.medication_info([item.medication_ref])))


@owner.patch("/<uuid:item_id>")
@require_auth("PHARMACY")
def update_inventory_item(item_id):
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=("unit_price", "low_stock_threshold", "is_available"))
    values = {
        "unit_price": fields.decimal("unit_price", required=False, minimum=Decimal("0"), maximum=_MAX_PRICE),
        "low_stock_threshold": fields.integer("low_stock_threshold", required=False, minimum=0, maximum=100_000),
        "is_available": fields.boolean("is_available", required=False),
    }
    if "quantity" in body:
        fields.errors["quantity"] = "Quantity changes only through stock movements."
    fields.raise_if_invalid()
    changes = {key: value for key, value in values.items() if key in body and value is not None}
    if not changes:
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})
    pharmacy_ref = _active_pharmacy().public_id
    with database.transaction() as session:
        item = stock.update_inventory_item(session, pharmacy_ref=pharmacy_ref, public_id=str(item_id), changes=changes, principal=principal)
        session.refresh(item)
    return ok(stock.item_view(item, medication_catalog.medication_info([item.medication_ref])))


@owner.post("/<uuid:item_id>/movements")
@require_auth("PHARMACY")
def add_movement(item_id):
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=("movement_type", "quantity_delta"))
    movement_type = fields.choice("movement_type", (RESTOCK, ADJUSTMENT))
    delta = fields.integer("quantity_delta", minimum=-stock.MAX_QUANTITY, maximum=stock.MAX_QUANTITY)
    if delta == 0:
        fields.errors["quantity_delta"] = "Must not be zero."
    if movement_type == RESTOCK and delta is not None and delta < 0:
        fields.errors["quantity_delta"] = "A restock must add stock. Use an ADJUSTMENT to remove."
    fields.raise_if_invalid()
    pharmacy = _active_pharmacy()
    pharmacy_ref = pharmacy.public_id
    with database.transaction() as session:
        current = stock.get_inventory_item(session, pharmacy_ref, str(item_id))
    lines = [(current.medication_ref, delta)] if movement_type == RESTOCK else []
    try:
        with stock_supplies.from_admin_stock(pharmacy_ref, pharmacy.name, lines) as supply_ref:
            with database.transaction() as session:
                item, movement = stock.record_movement(
                    session,
                    pharmacy_ref=pharmacy_ref,
                    public_id=str(item_id),
                    movement_type=movement_type,
                    delta=delta,
                    principal=principal,
                    supply_ref=supply_ref,
                )
                result = {"movement": stock.movement_view(movement), "item": stock.item_view(item, {})}
    except stock_supplies.AdminStockShortage as exc:
        raise _shortage_details(exc, {current.medication_ref: "quantity_delta"}) from exc
    result["item"]["medication"] = medication_catalog.medication_info([item.medication_ref]).get(item.medication_ref)
    return created(result)


@owner.get("/<uuid:item_id>/movements")
@require_auth("PHARMACY")
def list_movements(item_id):
    Fields(request.args, allowed=("limit", "offset")).raise_if_invalid()
    limit, offset = page_params()
    pharmacy_ref = _active_pharmacy().public_id
    with database.transaction() as session:
        item = stock.get_inventory_item(session, pharmacy_ref, str(item_id))
        rows, total = stock.movements_for(session, item, limit=limit, offset=offset)
        return page([stock.movement_view(m) for m in rows], total=total, limit=limit, offset=offset)
