from flask import Blueprint, g, request

from app import account_admin
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params
from medplat.web import ok, page

admin_patients_bp = Blueprint("auth_admin_patients", __name__, url_prefix="/api/v1/auth/admin/patients")


@admin_patients_bp.get("")
@require_auth("ADMIN")
def list_patients():
    fields = Fields(request.args, allowed=("status", "q", "limit", "offset"))
    status = fields.choice("status", account_admin.STATUSES, required=False)
    query = fields.string("q", required=False, max_len=100)
    fields.raise_if_invalid()
    limit, offset = page_params()
    items, total = account_admin.list_patients(status=status, query=query, limit=limit, offset=offset)
    return page(items, total=total, limit=limit, offset=offset)


@admin_patients_bp.get("/summary")
@require_auth("ADMIN")
def patients_summary():
    return ok(account_admin.summary())


@admin_patients_bp.post("/<uuid:user_id>/suspend")
@require_auth("ADMIN")
def suspend_patient(user_id):
    fields = Fields(json_body(), allowed=("reason",))
    reason = fields.string("reason", min_len=3, max_len=500, collapse_spaces=True)
    fields.raise_if_invalid()
    return ok(account_admin.suspend(str(user_id), reason=reason, principal=current_principal(), correlation_id=g.request_id))


@admin_patients_bp.post("/<uuid:user_id>/reactivate")
@require_auth("ADMIN")
def reactivate_patient(user_id):
    return ok(account_admin.reactivate(str(user_id), principal=current_principal(), correlation_id=g.request_id))
