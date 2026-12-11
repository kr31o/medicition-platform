"""واجهات order-service.

المريض:
    POST /api/v1/orders                              إنشاء طلب (Idempotency-Key إلزامي)   FR-ORD-01/02/03
    POST /api/v1/orders/prescriptions                صورة وصفة لصيدلية → IN_REVIEW (multipart، Idempotency-Key)  [قرار المستخدم]
    GET  /api/v1/orders                              طلباتي فقط                             FR-ORD-14، FR-PAT-06
    GET  /api/v1/orders/<id>                         طلب مع سجله
    GET  /api/v1/orders/<id>/prescription            صورة الوصفة
    POST /api/v1/orders/<id>/approve                 موافقة على عرض الوصفة: QUOTED → PENDING
    POST /api/v1/orders/<id>/cancel                  إلغاء ما دام لم يُصرف (ورفض العرض إلغاء)  FR-ORD-11/12

الصيدلية (الـ tenant من الـ token):
    GET  /api/v1/pharmacy/orders                     طابور طلباتي فقط                       FR-ORD-15، FR-PHARM-10
    GET  /api/v1/pharmacy/orders/summary             عدد الطلبات في كل حالة
    GET  /api/v1/pharmacy/orders/<id>
    GET  /api/v1/pharmacy/orders/<id>/prescription   صورة الوصفة
    POST /api/v1/pharmacy/orders/<id>/quote          عرض الوصفة: أدوية من المخزون + الناقص: IN_REVIEW → QUOTED
    POST /api/v1/pharmacy/orders/<id>/dispense       قبول = صرف: PENDING → DISPENSED + خصم المخزون   FR-ORD-13
    POST /api/v1/pharmacy/orders/<id>/reject         رفض قبل الصرف (سبب إلزامي)             FR-ORD-07
    PUT|DELETE /api/v1/pharmacy/orders/<id>/items/<item>/dose-plan   طريقة الاستعمال المقترحة [قرار المستخدم]

المحادثات (المريض والصيدلية، كلٌّ في نطاقه) [قرار المستخدم]:
    GET  /api/v1/conversations                       محادثاتي التي فيها رسائل، الأحدث أولًا
    GET  /api/v1/conversations/unread-count          عدد الرسائل غير المقروءة
    POST /api/v1/conversations                       المريض يراسل صيدلية: { pharmacy_id }
    POST /api/v1/conversations/for-order/<order_id>  محادثة طلب
    GET  /api/v1/conversations/<id>?after=|before=   الرسائل
    POST /api/v1/conversations/<id>/messages         رسالة جديدة: { body }
    POST /api/v1/conversations/<id>/read             قرأت حتى آخر رسالة

[قرار المستخدم] لا صفحة طلبات للأدمن: الطلبات بين المريض والصيدلية وحدهما.

داخلي:
    GET  /internal/v1/orders/by-deduction/<ref>      للمطابقة في pharmacy-service
    POST /internal/v1/orders/deductions/status       نفس السؤال لمئات الخصومات دفعة واحدة
"""

from __future__ import annotations

import re
import uuid

from flask import Blueprint, request, send_file

from app import conversations, dispense as dispensing, dose_plans, orders, placement, prescriptions
from app.config import settings
from app.models import database, ORDER_STATUSES
from medplat.web import created, NotFound, ok, page, ValidationFailed
from medplat.internal import require_internal
from medplat.security import current_principal, require_auth, resolve_pharmacy_tenant
from medplat.validation import Fields, json_body, page_params

patient = Blueprint("orders_patient", __name__, url_prefix="/api/v1/orders")
pharmacy = Blueprint("orders_pharmacy", __name__, url_prefix="/api/v1/pharmacy/orders")
internal = Blueprint("orders_internal", __name__, url_prefix="/internal/v1/orders")
messaging = Blueprint("conversations", __name__, url_prefix="/api/v1/conversations")

_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_PHARMACY_ACTIONS = ("reject",)


def _status_filter(fields: Fields) -> tuple[str, ...] | None:
    raw = fields.string("status", required=False, max_len=120)
    if not raw:
        return None
    statuses = tuple(dict.fromkeys(part.strip().upper() for part in raw.split(",") if part.strip()))
    unknown = [s for s in statuses if s not in ORDER_STATUSES]
    if unknown:
        fields.errors["status"] = f"Unknown status: {', '.join(unknown)}."
    return statuses


def _reason(required: bool) -> str | None:
    body = json_body() if request.content_length else {}
    fields = Fields(body, allowed=("reason",))
    reason = fields.string("reason", required=required, min_len=3, max_len=500)
    fields.raise_if_invalid()
    return reason


def _detail(order, audience: str):
    with database.transaction() as session:
        rows = orders.history(session, order)
    return {**orders.order_view(order, audience=audience), "history": [orders.history_view(h) for h in rows]}


def _idempotency_key(fields: Fields) -> str:
    key = request.headers.get("Idempotency-Key", "").strip()
    if not _IDEMPOTENCY_KEY.fullmatch(key):
        fields.errors["Idempotency-Key"] = "Header is required: 8-64 characters of A-Z, a-z, 0-9, _ or -."
    return key


def _lines(fields: Fields) -> list[tuple[str, int]]:
    """سطور { medication_id, quantity } بلا تكرار للدواء."""
    lines: list[tuple[str, int]] = []
    seen: set[str] = set()
    for index, raw in enumerate(fields.items("items", max_items=settings().max_items)):
        child = fields.nested(f"items[{index}]", raw, allowed=("medication_id", "quantity"))
        if child is None:
            continue
        medication = child.uuid("medication_id")
        quantity = child.integer("quantity", minimum=1, maximum=100)
        fields.absorb(child)
        if medication in seen:
            fields.errors[f"items[{index}].medication_id"] = "Duplicate medication in items."
        elif medication and quantity:
            seen.add(medication)
            lines.append((medication, quantity))
    return lines


def _send_prescription(order):
    path, meta = prescriptions.prescription_file(order)
    response = send_file(path, mimetype=meta.content_type, as_attachment=False, download_name=meta.original_filename, max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response


# ----------------------------------------------------------------------------- patient


@patient.post("")
@require_auth("PATIENT")
def create_order():
    principal = current_principal()
    fields = Fields(json_body(), allowed=("pharmacy_id", "items", "note"))
    key = _idempotency_key(fields)
    pharmacy_ref = fields.uuid("pharmacy_id")
    note = fields.string("note", required=False, max_len=500)
    lines = _lines(fields)
    fields.raise_if_invalid()

    result = placement.place(
        principal=principal, idempotency_key=key, pharmacy_ref=pharmacy_ref, lines=lines, note=note
    )
    view = orders.order_view(result.order, audience="PATIENT")
    if result.replayed:
        response, status = ok(view)
        response.headers["Idempotent-Replayed"] = "true"
        return response, status
    return created(view)


@patient.post("/prescriptions")
@require_auth("PATIENT")
def send_prescription():
    principal = current_principal()
    # الحد العام 64KB يبقى لكل المسارات؛ هذا المسار وحده يقبل صورة.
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
    view = orders.order_view(result.order, audience="PATIENT")
    if result.replayed:
        response, status = ok(view)
        response.headers["Idempotent-Replayed"] = "true"
        return response, status
    return created(view)


@patient.get("")
@require_auth("PATIENT")
def list_my_orders():
    fields = Fields(request.args, allowed=("status", "limit", "offset"))
    statuses = _status_filter(fields)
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
        order = orders.load(session, str(order_id), patient_user_ref=current_principal().user_ref)
    return ok(_detail(order, "PATIENT"))


@patient.get("/<uuid:order_id>/prescription")
@require_auth("PATIENT")
def my_prescription(order_id):
    with database.transaction() as session:
        order = orders.load(session, str(order_id), patient_user_ref=current_principal().user_ref)
    return _send_prescription(order)


@patient.post("/<uuid:order_id>/approve")
@require_auth("PATIENT")
def approve_quote(order_id):
    if request.content_length:
        Fields(json_body(), allowed=()).raise_if_invalid()
    order = prescriptions.approve(order_public_id=str(order_id), principal=current_principal())
    return ok(_detail(order, "PATIENT"))


@patient.post("/<uuid:order_id>/cancel")
@require_auth("PATIENT")
def cancel_order(order_id):
    principal = current_principal()
    reason = _reason(required=False)
    with database.transaction() as session:
        order = orders.load(session, str(order_id), patient_user_ref=principal.user_ref, lock=True)
        orders.transition(session, order, action="cancel", reason=reason, principal=principal)
        session.refresh(order)
    return ok(_detail(order, "PATIENT"))


# ----------------------------------------------------------------------------- pharmacy


def _tenant() -> str:
    return resolve_pharmacy_tenant(current_principal()).pharmacy_ref


@pharmacy.get("")
@require_auth("PHARMACY")
def pharmacy_queue():
    fields = Fields(request.args, allowed=("status", "limit", "offset"))
    statuses = _status_filter(fields)
    fields.raise_if_invalid()
    limit, offset = page_params()
    pharmacy_ref = _tenant()
    with database.transaction() as session:
        rows, total = orders.list_orders(
            session, pharmacy_ref=pharmacy_ref, statuses=statuses, limit=limit, offset=offset, oldest_first=True
        )
        return page([orders.order_view(o, audience="PHARMACY") for o in rows], total=total, limit=limit, offset=offset)


@pharmacy.get("/summary")
@require_auth("PHARMACY")
def pharmacy_summary():
    pharmacy_ref = _tenant()
    with database.transaction() as session:
        return ok(orders.status_counts(session, pharmacy_ref=pharmacy_ref))


@pharmacy.get("/<uuid:order_id>")
@require_auth("PHARMACY")
def pharmacy_order(order_id):
    pharmacy_ref = _tenant()
    with database.transaction() as session:
        order = orders.load(session, str(order_id), pharmacy_ref=pharmacy_ref)
    return ok(_detail(order, "PHARMACY"))


@pharmacy.get("/<uuid:order_id>/prescription")
@require_auth("PHARMACY")
def pharmacy_prescription(order_id):
    pharmacy_ref = _tenant()
    with database.transaction() as session:
        order = orders.load(session, str(order_id), pharmacy_ref=pharmacy_ref)
    return _send_prescription(order)


@pharmacy.post("/<uuid:order_id>/quote")
@require_auth("PHARMACY")
def quote_prescription(order_id):
    fields = Fields(json_body(), allowed=("items", "missing"))
    lines = _lines(fields)
    missing = prescriptions.read_missing(fields)
    fields.raise_if_invalid()
    pharmacy_ref = _tenant()
    order = prescriptions.quote(
        order_public_id=str(order_id), pharmacy_ref=pharmacy_ref, lines=lines, missing=missing, principal=current_principal()
    )
    return ok(_detail(order, "PHARMACY"))


@pharmacy.put("/<uuid:order_id>/items/<uuid:item_id>/dose-plan")
@require_auth("PHARMACY")
def put_dose_plan(order_id, item_id):
    fields = Fields(json_body(), allowed=("days_of_week", "times", "duration_days", "instructions"))
    plan = dose_plans.read(fields)
    fields.raise_if_invalid()
    order = dose_plans.set_plan(
        order_public_id=str(order_id), item_public_id=str(item_id), pharmacy_ref=_tenant(), plan=plan, principal=current_principal()
    )
    return ok(_detail(order, "PHARMACY"))


@pharmacy.delete("/<uuid:order_id>/items/<uuid:item_id>/dose-plan")
@require_auth("PHARMACY")
def delete_dose_plan(order_id, item_id):
    order = dose_plans.set_plan(
        order_public_id=str(order_id), item_public_id=str(item_id), pharmacy_ref=_tenant(), plan=None, principal=current_principal()
    )
    return ok(_detail(order, "PHARMACY"))


def _is_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value.lower()
    except (ValueError, AttributeError, TypeError):
        return False


@pharmacy.post("/<uuid:order_id>/<action>")
@require_auth("PHARMACY")
def pharmacy_action(order_id, action):
    principal = current_principal()
    if action == "dispense":
        # [قرار المستخدم] مع الصرف مواعيد كل صنف (اختيارية): {"dose_plans": {"<item_id>": خطة}}.
        plans: dict[str, dict | None] = {}
        if request.content_length:
            body = json_body()
            fields = Fields(body, allowed=("dose_plans",))
            raw_plans = body.get("dose_plans") or {}
            if not isinstance(raw_plans, dict):
                fields.errors["dose_plans"] = "Must be an object keyed by order item id."
                raw_plans = {}
            for item_ref, raw in raw_plans.items():
                if raw is None and _is_uuid(item_ref):
                    # null: بلا مواعيد لهذا الصنف (يمسح ما كُتب له قبل الصرف).
                    plans[item_ref] = None
                    continue
                child = fields.nested(f"dose_plans.{item_ref}", raw, allowed=("days_of_week", "times", "duration_days", "instructions"))
                if child is None:
                    continue
                if not _is_uuid(item_ref):
                    fields.errors[f"dose_plans.{item_ref}"] = "Unknown order item."
                    continue
                plan = dose_plans.read(child)
                fields.absorb(child)
                plans[item_ref] = plan
            fields.raise_if_invalid()
        pharmacy_ref = _tenant()
        dose_plans.set_plans(order_public_id=str(order_id), pharmacy_ref=pharmacy_ref, plans=plans)
        order = dispensing.dispense(order_public_id=str(order_id), pharmacy_ref=pharmacy_ref, principal=principal)
        return ok(_detail(order, "PHARMACY"))
    if action not in _PHARMACY_ACTIONS:
        raise NotFound("The requested resource was not found.")
    reason = _reason(required=orders.TRANSITIONS[action][3])
    pharmacy_ref = _tenant()
    with database.transaction() as session:
        order = orders.load(session, str(order_id), pharmacy_ref=pharmacy_ref, lock=True)
        orders.transition(session, order, action=action, reason=reason, principal=principal)
        session.refresh(order)
    return ok(_detail(order, "PHARMACY"))


# ----------------------------------------------------------------------------- internal


@internal.get("/by-deduction/<uuid:deduction_ref>")
@require_internal
def by_deduction(deduction_ref):
    with database.transaction() as session:
        return ok(orders.committed_deduction(session, str(deduction_ref), settings().dispense_attempt_ttl_seconds))


@internal.post("/deductions/status")
@require_internal
def deductions_status():
    fields = Fields(json_body(), allowed=("refs",))
    refs = []
    for index, raw in enumerate(fields.items("refs", max_items=500)):
        child = Fields({"ref": raw}, prefix=f"refs[{index}].")
        value = child.uuid("ref")
        fields.absorb(child)
        if value:
            refs.append(value)
    fields.raise_if_invalid()
    with database.transaction() as session:
        return ok({"items": orders.committed_deductions(session, refs, settings().dispense_attempt_ttl_seconds)})



# ----------------------------------------------------------------------------- المحادثات [قرار المستخدم]


@messaging.get("")
@require_auth("PATIENT", "PHARMACY")
def list_conversations():
    Fields(request.args, allowed=("limit", "offset")).raise_if_invalid()
    limit, offset = page_params()
    items, total = conversations.list_for(current_principal(), limit=limit, offset=offset)
    return page(items, total=total, limit=limit, offset=offset)


@messaging.get("/unread-count")
@require_auth("PATIENT", "PHARMACY")
def unread_messages():
    return ok({"unread": conversations.unread_total(current_principal())})


@messaging.post("")
@require_auth("PATIENT")
def start_conversation():
    fields = Fields(json_body(), allowed=("pharmacy_id",))
    pharmacy_ref = fields.uuid("pharmacy_id")
    fields.raise_if_invalid()
    view, was_created = conversations.open_general(current_principal(), pharmacy_ref)
    return created(view) if was_created else ok(view)


@messaging.post("/for-order/<uuid:order_id>")
@require_auth("PATIENT", "PHARMACY")
def order_conversation(order_id):
    if request.content_length:
        Fields(json_body(), allowed=()).raise_if_invalid()
    view, was_created = conversations.open_for_order(current_principal(), str(order_id))
    return created(view) if was_created else ok(view)


@messaging.get("/<uuid:conversation_id>")
@require_auth("PATIENT", "PHARMACY")
def conversation_thread(conversation_id):
    fields = Fields(request.args, allowed=("after", "before"))
    after = fields.uuid("after", required=False)
    before = fields.uuid("before", required=False)
    if after and before:
        fields.errors["before"] = "Use either 'after' or 'before'."
    fields.raise_if_invalid()
    return ok(conversations.thread(current_principal(), str(conversation_id), after=after, before=before))


@messaging.post("/<uuid:conversation_id>/messages")
@require_auth("PATIENT", "PHARMACY")
def send_message(conversation_id):
    fields = Fields(json_body(), allowed=("body",))
    body = fields.string("body", max_len=1000)
    fields.raise_if_invalid()
    return created(conversations.send(current_principal(), str(conversation_id), body))


@messaging.post("/<uuid:conversation_id>/read")
@require_auth("PATIENT", "PHARMACY")
def read_conversation(conversation_id):
    if request.content_length:
        Fields(json_body(), allowed=()).raise_if_invalid()
    return ok(conversations.mark_read(current_principal(), str(conversation_id)))
