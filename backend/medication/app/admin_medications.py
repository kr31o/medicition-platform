from decimal import Decimal
from typing import Any

from flask import Blueprint, request

from app import catalog, stock
from app.models import CATEGORIES, DOSAGE_FORMS, PACK_UNITS
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params
from medplat.web import created, ok, page, ValidationFailed

admin = Blueprint("medications_admin", __name__, url_prefix="/api/v1/admin/medications")
_MAX_PACK_SIZE = Decimal("100000")


def _read_fields(fields: Fields, *, required: bool) -> dict[str, Any]:
    return {
        "brand_name": fields.string("brand_name", required=required, max_len=150, collapse_spaces=True),
        "generic_name": fields.string("generic_name", required=required, max_len=150, collapse_spaces=True),
        "strength": fields.string("strength", required=required, max_len=50, collapse_spaces=True),
        "dosage_form": fields.choice("dosage_form", DOSAGE_FORMS, required=required),
        "category": fields.choice("category", CATEGORIES, required=False, default="OTHER" if required else None),
        "manufacturer": fields.string("manufacturer", required=False, max_len=120, collapse_spaces=True),
        "pack_size": fields.decimal(
            "pack_size", required=required, minimum=Decimal("0.01"), maximum=_MAX_PACK_SIZE
        ),
        "pack_unit": fields.choice("pack_unit", PACK_UNITS, required=required),
        "description": fields.string("description", required=False, max_len=2000),
        "stock_quantity": fields.integer("stock_quantity", required=False, minimum=0, maximum=stock.MAX_STOCK),
        "low_stock_threshold": fields.integer("low_stock_threshold", required=False, minimum=0, maximum=stock.MAX_STOCK),
    }


def _admin_view(medication):
    return catalog.to_view(medication, include_status=True, include_stock=True)


@admin.post("")
@require_auth("ADMIN")
def create_medication():
    fields = Fields(json_body(), allowed=catalog.CREATE_FIELDS)
    data = _read_fields(fields, required=True)
    for optional in ("stock_quantity", "low_stock_threshold"):
        if data[optional] is None:
            del data[optional]
    fields.raise_if_invalid()
    medication = catalog.create_medication(data, current_principal())
    return created(_admin_view(medication))


@admin.patch("/<uuid:medication_id>")
@require_auth("ADMIN")
def update_medication(medication_id):
    body = json_body()
    fields = Fields(body, allowed=catalog.EDITABLE_FIELDS)
    values = _read_fields(fields, required=False)
    values.pop("stock_quantity")
    values["is_active"] = fields.boolean("is_active", required=False)
    fields.raise_if_invalid()

    changes = {key: value for key, value in values.items() if key in body and value is not None}
    for optional in ("description", "manufacturer"):
        if optional in body and (body[optional] is None or (isinstance(body[optional], str) and not body[optional].strip())):
            changes[optional] = None
    if not changes:
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})
    medication = catalog.update_medication(str(medication_id), changes, current_principal())
    return ok(_admin_view(medication))


@admin.get("/summary")
@require_auth("ADMIN")
def admin_summary():
    return ok(catalog.admin_summary())


@admin.post("/<uuid:medication_id>/stock-movements")
@require_auth("ADMIN")
def add_stock_movement(medication_id):
    fields = Fields(json_body(), allowed=("movement_type", "quantity", "note"))
    movement_type = fields.choice("movement_type", stock.ADMIN_MOVEMENTS)
    minimum = 0 if movement_type == stock.COUNT else 1
    quantity = fields.integer("quantity", minimum=minimum, maximum=stock.MAX_STOCK)
    note = fields.string("note", required=False, max_len=255, collapse_spaces=True)
    fields.raise_if_invalid()
    public_id, movement = stock.admin_move(
        str(medication_id), movement_type=movement_type, quantity=quantity, note=note, principal=current_principal()
    )
    medication = catalog.get_medication_by_id(public_id, include_inactive=True)
    return created({"medication": _admin_view(medication), "movement": movement})


@admin.get("/<uuid:medication_id>/stock-movements")
@require_auth("ADMIN")
def list_stock_movements(medication_id):
    Fields(request.args, allowed=("limit", "offset")).raise_if_invalid()
    limit, offset = page_params(default_limit=20, max_limit=100)
    items, total = stock.movements(str(medication_id), limit=limit, offset=offset)
    return page(items, total=total, limit=limit, offset=offset)
