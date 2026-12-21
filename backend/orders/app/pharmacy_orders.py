from __future__ import annotations

import uuid

from flask import Blueprint, request

from app import dispense, dose_plans, orders, prescriptions
from app.models import database
from app.order_helpers import order_details, read_order_lines, read_order_statuses, read_reason, send_prescription_file
from medplat.security import current_principal, require_auth, resolve_pharmacy_tenant
from medplat.validation import Fields, json_body, page_params
from medplat.web import NotFound, ok, page

pharmacy = Blueprint("orders_pharmacy", __name__, url_prefix="/api/v1/pharmacy/orders")
DOSE_PLAN_FIELDS = ("days_of_week", "times", "duration_days", "instructions")


def _pharmacy_id() -> str:
    return resolve_pharmacy_tenant(current_principal()).pharmacy_ref


@pharmacy.get("")
@require_auth("PHARMACY")
def pharmacy_queue():
    fields = Fields(request.args, allowed=("status", "limit", "offset"))
    statuses = read_order_statuses(fields)
    fields.raise_if_invalid()
    limit, offset = page_params()
    pharmacy_ref = _pharmacy_id()
    with database.transaction() as session:
        rows, total = orders.list_orders(
            session, pharmacy_ref=pharmacy_ref, statuses=statuses, limit=limit, offset=offset, oldest_first=True
        )
        return page([orders.order_view(o, audience="PHARMACY") for o in rows], total=total, limit=limit, offset=offset)


@pharmacy.get("/summary")
@require_auth("PHARMACY")
def pharmacy_summary():
    pharmacy_ref = _pharmacy_id()
    with database.transaction() as session:
        return ok(orders.status_counts(session, pharmacy_ref=pharmacy_ref))


@pharmacy.get("/<uuid:order_id>")
@require_auth("PHARMACY")
def pharmacy_order(order_id):
    pharmacy_ref = _pharmacy_id()
    with database.transaction() as session:
        order = orders.get_order_by_id(session, str(order_id), pharmacy_ref=pharmacy_ref)
    return ok(order_details(order, "PHARMACY"))


@pharmacy.get("/<uuid:order_id>/prescription")
@require_auth("PHARMACY")
def pharmacy_prescription(order_id):
    pharmacy_ref = _pharmacy_id()
    with database.transaction() as session:
        order = orders.get_order_by_id(session, str(order_id), pharmacy_ref=pharmacy_ref)
    return send_prescription_file(order)


@pharmacy.post("/<uuid:order_id>/quote")
@require_auth("PHARMACY")
def quote_prescription(order_id):
    fields = Fields(json_body(), allowed=("items", "missing"))
    lines = read_order_lines(fields)
    missing = prescriptions.read_missing(fields)
    fields.raise_if_invalid()
    pharmacy_ref = _pharmacy_id()
    order = prescriptions.quote(
        order_public_id=str(order_id), pharmacy_ref=pharmacy_ref, lines=lines, missing=missing, principal=current_principal()
    )
    return ok(order_details(order, "PHARMACY"))


@pharmacy.put("/<uuid:order_id>/items/<uuid:item_id>/dose-plan")
@require_auth("PHARMACY")
def put_dose_plan(order_id, item_id):
    fields = Fields(json_body(), allowed=DOSE_PLAN_FIELDS)
    plan = dose_plans.read(fields)
    fields.raise_if_invalid()
    order = dose_plans.set_plan(
        order_public_id=str(order_id), item_public_id=str(item_id), pharmacy_ref=_pharmacy_id(), plan=plan, principal=current_principal()
    )
    return ok(order_details(order, "PHARMACY"))


@pharmacy.delete("/<uuid:order_id>/items/<uuid:item_id>/dose-plan")
@require_auth("PHARMACY")
def delete_dose_plan(order_id, item_id):
    order = dose_plans.set_plan(
        order_public_id=str(order_id), item_public_id=str(item_id), pharmacy_ref=_pharmacy_id(), plan=None, principal=current_principal()
    )
    return ok(order_details(order, "PHARMACY"))


def _is_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value.lower()
    except (ValueError, AttributeError, TypeError):
        return False


def _read_dispense_plans() -> dict[str, dict | None]:
    if not request.content_length:
        return {}
    plans: dict[str, dict | None] = {}
    body = json_body()
    fields = Fields(body, allowed=("dose_plans",))
    raw_plans = body.get("dose_plans") or {}
    if not isinstance(raw_plans, dict):
        fields.errors["dose_plans"] = "Must be an object keyed by order item id."
        raw_plans = {}
    for item_ref, raw in raw_plans.items():
        if raw is None and _is_uuid(item_ref):
            plans[item_ref] = None
            continue
        child = fields.nested(f"dose_plans.{item_ref}", raw, allowed=DOSE_PLAN_FIELDS)
        if child is None:
            continue
        if not _is_uuid(item_ref):
            fields.errors[f"dose_plans.{item_ref}"] = "Unknown order item."
            continue
        plan = dose_plans.read(child)
        fields.absorb(child)
        plans[item_ref] = plan
    fields.raise_if_invalid()
    return plans


@pharmacy.post("/<uuid:order_id>/<action>")
@require_auth("PHARMACY")
def pharmacy_action(order_id, action):
    principal = current_principal()
    if action == "dispense":
        plans = _read_dispense_plans()
        pharmacy_ref = _pharmacy_id()
        dose_plans.set_plans(order_public_id=str(order_id), pharmacy_ref=pharmacy_ref, plans=plans)
        order = dispense.dispense(order_public_id=str(order_id), pharmacy_ref=pharmacy_ref, principal=principal)
        return ok(order_details(order, "PHARMACY"))
    if action != "reject":
        raise NotFound("The requested resource was not found.")
    reason = read_reason(required=orders.TRANSITIONS[action][3])
    pharmacy_ref = _pharmacy_id()
    with database.transaction() as session:
        order = orders.get_order_by_id(session, str(order_id), pharmacy_ref=pharmacy_ref, lock=True)
        orders.transition(session, order, action=action, reason=reason, principal=principal)
        session.refresh(order)
    return ok(order_details(order, "PHARMACY"))
