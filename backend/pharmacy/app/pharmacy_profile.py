from __future__ import annotations

from decimal import Decimal
from typing import Any

from flask import Blueprint, request

from app import documents, opening_hours, pharmacies, pharmacists
from app.config import settings
from app.models import DOCUMENT_TYPES, database
from medplat.security import current_principal, require_auth
from medplat.uploads import clean_filename
from medplat.validation import Fields, json_body
from medplat.web import ValidationFailed, created, no_content, ok

owner = Blueprint("pharmacy_owner", __name__, url_prefix="/api/v1/pharmacies/me")


def read_profile(fields: Fields, *, required: bool) -> dict[str, Any]:
    values = {
        "name": fields.string("name", required=required, min_len=2, max_len=150, collapse_spaces=True),
        "phone": fields.phone("phone", required=required),
        "city": fields.string("city", required=required, min_len=2, max_len=100),
        "address_line": fields.string("address_line", required=required, min_len=5, max_len=255),
        "latitude": fields.decimal(
            "latitude", required=required, minimum=Decimal("-90"), maximum=Decimal("90"), places=6
        ),
        "longitude": fields.decimal(
            "longitude", required=required, minimum=Decimal("-180"), maximum=Decimal("180"), places=6
        ),
    }
    if values["longitude"] == Decimal("-180"):
        values["longitude"] = Decimal("180")
    return values


def read_hours(fields: Fields, body: dict, *, required: bool) -> dict[str, Any] | None:
    if not required and not any(key in body for key in opening_hours.HOURS_FIELDS):
        return None
    open_24h = fields.boolean("open_24h", required=False, default=False)
    days: list[int] = []
    for index, raw in enumerate(fields.items("closed_days", required=False, min_items=0, max_items=6)):
        if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 7:
            fields.errors[f"closed_days[{index}]"] = "Must be a weekday number between 1 (Monday) and 7 (Sunday)."
        else:
            days.append(raw)
    if open_24h:
        for key in ("opens_at", "closes_at"):
            if body.get(key) not in (None, ""):
                fields.errors[key] = "Must be empty when open_24h is true."
        opens_at = closes_at = None
    else:
        opens_at = fields.time_of_day("opens_at")
        closes_at = fields.time_of_day("closes_at")
        if opens_at is not None and opens_at == closes_at:
            fields.errors["closes_at"] = "Must differ from opens_at (use open_24h for a pharmacy that never closes)."
    return {"open_24h": bool(open_24h), "opens_at": opens_at, "closes_at": closes_at, "closed_days": opening_hours.days_mask(days)}


def _changes(body: dict, values: dict, opening: dict | None = None) -> dict:
    changes = {key: value for key, value in values.items() if key in body and value is not None}
    changes.update(opening or {})
    if not changes:
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})
    return changes


@owner.post("")
@require_auth("PHARMACY")
def create_profile():
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=pharmacies.PROFILE_FIELDS)
    values = {**read_profile(fields, required=True), **read_hours(fields, body, required=True)}
    fields.raise_if_invalid()
    with database.transaction() as session:
        pharmacy = pharmacies.create_profile(session, principal, values)
        session.refresh(pharmacy)
        return created(pharmacies.owner_view(pharmacy))


@owner.get("")
@require_auth("PHARMACY")
def get_profile():
    with database.transaction() as session:
        return ok(pharmacies.owner_view(pharmacies.own_pharmacy(session, current_principal())))


@owner.patch("")
@require_auth("PHARMACY")
def update_profile():
    body = json_body()
    fields = Fields(body, allowed=pharmacies.PROFILE_FIELDS)
    values = read_profile(fields, required=False)
    opening = read_hours(fields, body, required=False)
    fields.raise_if_invalid()
    changes = _changes(body, values, opening)
    with database.transaction() as session:
        pharmacy = pharmacies.update_profile(session, current_principal(), changes)
        session.refresh(pharmacy)
        return ok(pharmacies.owner_view(pharmacy))


@owner.post("/resubmit")
@require_auth("PHARMACY")
def resubmit():
    principal = current_principal()
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, principal, lock=True)
        pharmacies.change_status(session, pharmacy, action="resubmit", reason=None, principal=principal)
        session.refresh(pharmacy)
        return ok(pharmacies.owner_view(pharmacy))


@owner.get("/history")
@require_auth("PHARMACY")
def get_history():
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, current_principal())
        return ok([pharmacies.history_view(row) for row in pharmacies.history(session, pharmacy)])


@owner.get("/documents")
@require_auth("PHARMACY")
def list_documents():
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, current_principal())
        return ok([documents.format_document(d) for d in documents.list_for(session, pharmacy)])


@owner.post("/documents")
@require_auth("PHARMACY")
def upload_document():
    principal = current_principal()
    request.max_content_length = settings().upload_max_bytes + 64 * 1024
    if request.mimetype != "multipart/form-data":
        raise ValidationFailed("Request validation failed.", details={"body": "Use multipart/form-data."})

    fields = Fields(request.form, allowed=("document_type",))
    document_type = fields.choice("document_type", DOCUMENT_TYPES)
    for key in request.files:
        if key != "file":
            fields.errors[key] = "Unknown field."
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        fields.errors["file"] = "This field is required."
    fields.raise_if_invalid()

    stored_key = None
    pharmacy = None
    try:
        with database.transaction() as session:
            pharmacy = pharmacies.own_pharmacy(session, principal, lock=True)
            documents.check_capacity(session, pharmacy)
            stored = documents.store(pharmacy, upload)
            stored_key = stored.storage_key
            document = documents.record_upload(
                session,
                pharmacy,
                stored=stored,
                document_type=document_type,
                original_filename=clean_filename(upload.filename, fallback="document"),
                principal=principal,
            )
            session.refresh(document)
            result = documents.format_document(document)
    except Exception:
        if stored_key and pharmacy is not None:
            documents.remove_file(pharmacy, stored_key)
        raise
    return created(result)


@owner.get("/documents/<uuid:document_id>/file")
@require_auth("PHARMACY")
def download_document(document_id):
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, current_principal())
        document = documents.get_for(session, pharmacy, str(document_id))
    return documents.download_file(pharmacy, document)


@owner.delete("/documents/<uuid:document_id>")
@require_auth("PHARMACY")
def delete_document(document_id):
    principal = current_principal()
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, principal, lock=True)
        document = documents.get_for(session, pharmacy, str(document_id))
        storage_key = documents.delete(session, pharmacy, document, principal)
    documents.remove_file(pharmacy, storage_key)
    return no_content()


def _read_pharmacist(fields: Fields, *, required: bool) -> dict:
    return {
        "full_name": fields.string("full_name", required=required, min_len=2, max_len=120),
        "phone": fields.phone("phone", required=False),
    }


@owner.get("/pharmacists")
@require_auth("PHARMACY")
def list_pharmacists():
    fields = Fields(request.args, allowed=("include_inactive",))
    include_inactive = fields.boolean("include_inactive", required=False, default=False)
    fields.raise_if_invalid()
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, current_principal())
        rows = pharmacists.list_for(session, pharmacy, include_inactive=bool(include_inactive))
        return ok([pharmacists.format_pharmacist(p) for p in rows])


@owner.post("/pharmacists")
@require_auth("PHARMACY")
def add_pharmacist():
    principal = current_principal()
    fields = Fields(json_body(), allowed=pharmacists.FIELDS)
    values = _read_pharmacist(fields, required=True)
    fields.raise_if_invalid()
    values = {key: value for key, value in values.items() if value is not None}
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, principal)
        pharmacist = pharmacists.add(session, pharmacy, values, principal)
        session.refresh(pharmacist)
        return created(pharmacists.format_pharmacist(pharmacist))


@owner.patch("/pharmacists/<uuid:pharmacist_id>")
@require_auth("PHARMACY")
def update_pharmacist(pharmacist_id):
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=(*pharmacists.FIELDS, "is_active"))
    values = _read_pharmacist(fields, required=False)
    values["is_active"] = fields.boolean("is_active", required=False)
    fields.raise_if_invalid()
    changes = _changes(body, values)
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, principal)
        pharmacist = pharmacists.update_pharmacist(session, pharmacy, str(pharmacist_id), changes, principal)
        session.refresh(pharmacist)
        return ok(pharmacists.format_pharmacist(pharmacist))
