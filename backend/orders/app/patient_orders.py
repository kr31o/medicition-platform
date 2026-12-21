import re

from flask import Blueprint, request

from app import orders, order_placement, prescriptions
from app.config import settings
from app.models import database
from app.order_helpers import order_details, read_order_lines, read_order_statuses, read_reason, send_prescription_file
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params
from medplat.web import created, ok, page, ValidationFailed

patient = Blueprint("orders_patient", __name__, url_prefix="/api/v1/orders")
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def _idempotency_key(fields: Fields) -> str:
    key = request.headers.get("Idempotency-Key", "").strip()
    if not _IDEMPOTENCY_KEY.fullmatch(key):
        fields.errors["Idempotency-Key"] = "Header is required: 8-64 characters of A-Z, a-z, 0-9, _ or -."
    return key


def _order_response(result):
    view = orders.order_view(result.order, audience="PATIENT")
    if result.replayed:
        response, status = ok(view)
        response.headers["Idempotent-Replayed"] = "true"
        return response, status
    return created(view)


@patient.post("")
@require_auth("PATIENT")
def create_order():
    principal = current_principal()
    fields = Fields(json_body(), allowed=("pharmacy_id", "items", "note"))
    key = _idempotency_key(fields)
    pharmacy_ref = fields.uuid("pharmacy_id")
    note = fields.string("note", required=False, max_len=500)
    lines = read_order_lines(fields)
    fields.raise_if_invalid()

    result = order_placement.place(
        principal=principal, idempotency_key=key, pharmacy_ref=pharmacy_ref, lines=lines, note=note
    )
    return _order_response(result)


@patient.post("/prescriptions")
@require_auth("PATIENT")
def send_prescription():
    principal = current_principal()
    request.max_content_length = settings().prescription_max_bytes + 64 * 1024
    if request.mimetype != "multipart/form-data":
        raise ValidationFailed("Request validation failed.", details={"body": "Use multipart/form-data."})
    fields = Fields(request.form, allowed=("pharmacy_id", "note"))
    key = _idempotency_key(fields)
    pharmacy_ref = fields.uuid("pharmacy_id")
    note = fields.string("note", required=False, max_len=500)
    for name in request.files:
        if name != "file":
            fields.errors[name] = "Unknown field."
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        fields.errors["file"] = "This field is required."
    fields.raise_if_invalid()
    result = prescriptions.submit(
        principal=principal, idempotency_key=key, pharmacy_ref=pharmacy_ref, note=note, upload=upload
    )
    return _order_response(result)


@patient.get("")
@require_auth("PATIENT")
def list_my_orders():
    fields = Fields(request.args, allowed=("status", "limit", "offset"))
    statuses = read_order_statuses(fields)
    fields.raise_if_invalid()
    limit, offset = page_params()
    with database.transaction() as session:
        rows, total = orders.list_orders(
            session, patient_user_ref=current_principal().user_ref, statuses=statuses, limit=limit, offset=offset
        )
        return page([orders.order_view(o, audience="PATIENT") for o in rows], total=total, limit=limit, offset=offset)


@patient.get("/<uuid:order_id>")
@require_auth("PATIENT")
def get_my_order(order_id):
    with database.transaction() as session:
        order = orders.get_order_by_id(session, str(order_id), patient_user_ref=current_principal().user_ref)
    return ok(order_details(order, "PATIENT"))


@patient.get("/<uuid:order_id>/prescription")
@require_auth("PATIENT")
def my_prescription(order_id):
    with database.transaction() as session:
        order = orders.get_order_by_id(session, str(order_id), patient_user_ref=current_principal().user_ref)
    return send_prescription_file(order)


@patient.post("/<uuid:order_id>/approve")
@require_auth("PATIENT")
def approve_quote(order_id):
    if request.content_length:
        Fields(json_body(), allowed=()).raise_if_invalid()
    order = prescriptions.approve(order_public_id=str(order_id), principal=current_principal())
    return ok(order_details(order, "PATIENT"))


@patient.post("/<uuid:order_id>/cancel")
@require_auth("PATIENT")
def cancel_order(order_id):
    principal = current_principal()
    reason = read_reason(required=False)
    with database.transaction() as session:
        order = orders.get_order_by_id(session, str(order_id), patient_user_ref=principal.user_ref, lock=True)
        orders.transition(session, order, action="cancel", reason=reason, principal=principal)
        session.refresh(order)
    return ok(order_details(order, "PATIENT"))
