from typing import Any

from flask import Blueprint, request

from app import medication_requests
from app.models import REQUEST_STATUSES, REQUEST_TYPES
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params
from medplat.web import created, ok, page

requests_public = Blueprint("medication_requests", __name__, url_prefix="/api/v1/medication-requests")
requests_admin = Blueprint("medication_requests_admin", __name__, url_prefix="/api/v1/admin/medication-requests")


@requests_public.post("")
@require_auth("PATIENT", "PHARMACY")
def create_request():
    body = json_body()
    fields = Fields(body, allowed=("request_type", "medication_id", "medication_name", "details", "note"))
    request_type = fields.choice("request_type", REQUEST_TYPES)
    data: dict[str, Any] = {"request_type": request_type}
    if request_type == medication_requests.SHORTAGE:
        data["medication_id"] = fields.uuid("medication_id")
        for key in ("medication_name", "details"):
            if key in body:
                fields.errors[key] = "Only a NEW_MEDICATION request takes this field."
    elif request_type == medication_requests.NEW_MEDICATION:
        data["medication_name"] = fields.string("medication_name", min_len=2, max_len=150, collapse_spaces=True)
        data["details"] = fields.string("details", required=False, max_len=300, collapse_spaces=True)
        if "medication_id" in body:
            fields.errors["medication_id"] = "Only a SHORTAGE request takes a catalog medication."
    data["note"] = fields.string("note", required=False, max_len=500)
    fields.raise_if_invalid()
    return created(medication_requests.create_request(current_principal(), data))


@requests_public.get("")
@require_auth("PATIENT", "PHARMACY")
def list_my_requests():
    fields = Fields(request.args, allowed=("status", "limit", "offset"))
    status = fields.choice("status", REQUEST_STATUSES, required=False)
    fields.raise_if_invalid()
    limit, offset = page_params()
    items, total = medication_requests.list_own(current_principal(), status=status, limit=limit, offset=offset)
    return page(items, total=total, limit=limit, offset=offset)


@requests_admin.get("")
@require_auth("ADMIN")
def list_requests():
    fields = Fields(request.args, allowed=("status", "request_type", "limit", "offset"))
    status = fields.choice("status", REQUEST_STATUSES, required=False)
    request_type = fields.choice("request_type", REQUEST_TYPES, required=False)
    fields.raise_if_invalid()
    limit, offset = page_params()
    items, total = medication_requests.list_all(status=status, request_type=request_type, limit=limit, offset=offset)
    return page(items, total=total, limit=limit, offset=offset)


@requests_admin.get("/summary")
@require_auth("ADMIN")
def requests_summary():
    return ok(medication_requests.summary())


@requests_admin.post("/<uuid:request_id>/resolve")
@require_auth("ADMIN")
def resolve_request(request_id):
    fields = Fields(json_body(), allowed=("reply",))
    reply = fields.string("reply", required=False, max_len=500)
    fields.raise_if_invalid()
    return ok(medication_requests.answer(str(request_id), medication_requests.RESOLVED, reply, current_principal()))


@requests_admin.post("/<uuid:request_id>/reject")
@require_auth("ADMIN")
def reject_request(request_id):
    fields = Fields(json_body(), allowed=("reply",))
    reply = fields.string("reply", min_len=3, max_len=500)
    fields.raise_if_invalid()
    return ok(medication_requests.answer(str(request_id), medication_requests.REJECTED, reply, current_principal()))
