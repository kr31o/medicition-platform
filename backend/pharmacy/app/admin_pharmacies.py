from flask import Blueprint, request

from app import documents, pharmacies, pharmacists, pharmacy_search
from app.models import PHARMACY_STATUSES, database
from medplat.internal import InternalClient
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params
from medplat.web import DependencyUnavailable, NotFound, ok, page

admin = Blueprint("pharmacy_admin", __name__, url_prefix="/api/v1/admin/pharmacies")

_ADMIN_ACTIONS = {action for action, (_, _, role, _) in pharmacies.TRANSITIONS.items() if role == "ADMIN"}


@admin.get("")
@require_auth("ADMIN")
def list_pharmacies():
    fields = Fields(request.args, allowed=("status", "q", "limit", "offset"))
    status = fields.choice("status", PHARMACY_STATUSES, required=False)
    query = fields.string("q", required=False, max_len=100)
    fields.raise_if_invalid()
    limit, offset = page_params()
    with database.transaction() as session:
        rows, total = pharmacy_search.admin_list(session, status=status, query=query, limit=limit, offset=offset)
        return page([pharmacies.owner_view(p) for p in rows], total=total, limit=limit, offset=offset)


@admin.get("/summary")
@require_auth("ADMIN")
def summary():
    with database.transaction() as session:
        return ok(pharmacy_search.status_counts(session))


def _owner_contact(owner_user_ref: str) -> dict | None:
    try:
        response = InternalClient("auth").post("/internal/v1/users/contacts", json={"user_refs": [owner_user_ref]})
    except DependencyUnavailable:
        return None
    items = (response.data or {}).get("items", []) if response.ok else []
    return {"email": items[0]["email"], "phone": items[0]["phone"]} if items else None


@admin.get("/<uuid:pharmacy_id>", endpoint="get_pharmacy")
@require_auth("ADMIN")
def admin_get_pharmacy(pharmacy_id):
    with database.transaction() as session:
        pharmacy = pharmacies.by_public_id(session, str(pharmacy_id))
        return ok(
            {
                **pharmacies.owner_view(pharmacy),
                "owner": _owner_contact(pharmacy.owner_user_ref),
                "review_token": pharmacies.review_token_of(session, pharmacy),
                "documents": [documents.format_document(d) for d in documents.list_for(session, pharmacy)],
                "pharmacists": [
                    pharmacists.format_pharmacist(p) for p in pharmacists.list_for(session, pharmacy, include_inactive=True)
                ],
                "history": [pharmacies.history_view(h) for h in pharmacies.history(session, pharmacy)],
            }
        )


@admin.get("/<uuid:pharmacy_id>/documents/<uuid:document_id>/file", endpoint="download_document")
@require_auth("ADMIN")
def admin_download_document(pharmacy_id, document_id):
    with database.transaction() as session:
        pharmacy = pharmacies.by_public_id(session, str(pharmacy_id))
        document = documents.get_for(session, pharmacy, str(document_id))
    return documents.download_file(pharmacy, document)


@admin.post("/<uuid:pharmacy_id>/<action>")
@require_auth("ADMIN")
def change_status(pharmacy_id, action):
    if action not in _ADMIN_ACTIONS:
        raise NotFound("The requested resource was not found.")
    principal = current_principal()
    reason_required = pharmacies.TRANSITIONS[action][3]
    body = json_body() if request.content_length else {}
    fields = Fields(body, allowed=("reason", "review_token") if action == "approve" else ("reason",))
    reason = fields.string("reason", required=reason_required, min_len=3, max_len=500)
    review_token = fields.string("review_token", min_len=64, max_len=64) if action == "approve" else None
    fields.raise_if_invalid()

    with database.transaction() as session:
        pharmacy = pharmacies.by_public_id(session, str(pharmacy_id), lock=True)
        pharmacies.change_status(
            session, pharmacy, action=action, reason=reason, principal=principal, review_token=review_token
        )
        session.refresh(pharmacy)
        return ok(pharmacies.owner_view(pharmacy))
