"""مسارات pharmacy-service (الـ API)، مقسّمة حسب من يستعملها:

    owner     صاحب الصيدلية: ملفها، وثائقها، صيادلتها        /api/v1/pharmacies/me/...
    admin     الأدمن: القائمة، التفاصيل، الاعتماد والإيقاف     /api/v1/admin/pharmacies/...
    public    المريض: الدليل وصفحة الصيدلية وأدويتها         /api/v1/pharmacies/...
    internal  الخدمات الأخرى: هل الصيدلية معتمدة؟ ومن مالكها؟  /internal/v1/pharmacies/...

مخزون الصيدلية (/api/v1/inventory وتسعير الطلبات وخصمها) في app/inventory.py.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from flask import Blueprint, request, send_file
from sqlalchemy import select

from medplat.web import created, DependencyUnavailable, no_content, NotFound, ok, page, ValidationFailed
from medplat.internal import InternalClient, require_internal
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params

from app import documents, hours, pharmacies, pharmacists, stock
from app.config import settings
from app.models import ACTIVE, database, DOCUMENT_TYPES, Pharmacy, PHARMACY_STATUSES


# ======== فحص بيانات الملف المشتركة
# حقول ملف الصيدلية — مشتركة بين الإنشاء والتعديل.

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
    # -180 و 180 خط واحد، و ST_Distance_Sphere في MySQL يقبل (-180, 180] فقط:
    # صيدلية مخزنة على -180 كانت ستُفشل كل بحث قريب يشمل موقعها.
    if values["longitude"] == Decimal("-180"):
        values["longitude"] = Decimal("180")
    return values


def read_hours(fields: Fields, body: dict, *, required: bool) -> dict[str, Any] | None:
    """[قرار المستخدم] الدوام كمجموعة واحدة: open_24h، أو opens_at و closes_at؛ و closed_days.

    إلزامي عند إنشاء الملف. عند التعديل: None إن لم يُرسل أي حقل منه (لا تغيير).
    """
    if not required and not any(key in body for key in hours.HOURS_FIELDS):
        return None
    open_24h = fields.boolean("open_24h", required=False, default=False)
    days: list[int] = []
    for index, raw in enumerate(fields.items("closed_days", required=False, min_items=0, max_items=6)):
        if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 7:
            fields.errors[f"closed_days[{index}]"] = "Must be a weekday number between 1 (Monday) and 7 (Sunday)."
        else:
            days.append(raw)
    if len(set(days)) == 7:
        fields.errors["closed_days"] = "At least one day must be open."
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
    return {"open_24h": bool(open_24h), "opens_at": opens_at, "closes_at": closes_at, "closed_days": hours.days_mask(days)}


def read_reason(fields: Fields, *, required: bool) -> str | None:
    return fields.string("reason", required=required, min_len=3, max_len=500)


# ======== صاحب الصيدلية
# واجهات صاحب الصيدلية — كلها تحت /me، والصيدلية تُحدد من الـ token.
#
#     POST   /api/v1/pharmacies/me                               إنشاء الملف (PENDING_APPROVAL)  FR-PHARM-01
#     GET    /api/v1/pharmacies/me                               ملفي وحالته                      FR-PHARM-02/03
#     PATCH  /api/v1/pharmacies/me                               تعديل الملف والموقع الحالي والدوام FR-PHARM-02/08
#     POST   /api/v1/pharmacies/me/resubmit                      إعادة التقديم بعد الرفض          FR-PHARM-03
#     GET    /api/v1/pharmacies/me/history                       سجل الحالة                       FR-PHARM-04
#     GET    /api/v1/pharmacies/me/documents                     الوثائق                          FR-PHARM-05
#     POST   /api/v1/pharmacies/me/documents                     رفع وثيقة (multipart)
#     GET    /api/v1/pharmacies/me/documents/<id>/file           تنزيل
#     DELETE /api/v1/pharmacies/me/documents/<id>                حذف (قبل الاعتماد فقط)
#     GET    /api/v1/pharmacies/me/pharmacists                   الصيادلة                         FR-PHARM-06
#     POST   /api/v1/pharmacies/me/pharmacists
#     PATCH  /api/v1/pharmacies/me/pharmacists/<id>
#
# لا يوجد أي مسار هنا يقبل معرّف صيدلية من العميل (BR-010، FR-PHARM-07).

owner = Blueprint("pharmacy_owner", __name__, url_prefix="/api/v1/pharmacies/me")


def _changes(body: dict, values: dict, opening: dict | None = None) -> dict:
    changes = {key: value for key, value in values.items() if key in body and value is not None}
    # الدوام يُستبدل كله معًا: opens_at = None مقصودة حين يصير الدوام 24 ساعة.
    changes.update(opening or {})
    if not changes:
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})
    return changes


# ----------------------------------------------------------------------------- profile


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


# ----------------------------------------------------------------------------- documents


@owner.get("/documents")
@require_auth("PHARMACY")
def list_documents():
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, current_principal())
        return ok([documents.view(d) for d in documents.list_for(session, pharmacy)])


@owner.post("/documents")
@require_auth("PHARMACY")
def upload_document():
    principal = current_principal()
    # الحد العام 64KB يبقى لكل المسارات؛ هذا المسار وحده يقبل ملفًا.
    request.max_content_length = settings().upload_max_bytes + 64 * 1024
    if not request.mimetype == "multipart/form-data":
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
            # القفل يسلسل الرفع المتزامن لنفس الصيدلية، فلا يتجاوز حد العدد.
            pharmacy = pharmacies.own_pharmacy(session, principal, lock=True)
            documents.check_capacity(session, pharmacy)
            stored = documents.store(pharmacy, upload)
            stored_key = stored.storage_key
            document = documents.record_upload(
                session,
                pharmacy,
                stored=stored,
                document_type=document_type,
                original_filename=documents.clean_filename(upload.filename),
                principal=principal,
            )
            session.refresh(document)
            result = documents.view(document)
    except Exception:
        # الملف كُتب لكن الـ transaction لم تكتمل: لا نترك ملفًا بلا صف.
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
    return _send(pharmacy, document)


@owner.delete("/documents/<uuid:document_id>")
@require_auth("PHARMACY")
def delete_document(document_id):
    principal = current_principal()
    with database.transaction() as session:
        pharmacy = pharmacies.own_pharmacy(session, principal, lock=True)
        document = documents.get_for(session, pharmacy, str(document_id))
        storage_key = documents.delete(session, pharmacy, document, principal)
    # الملف يُحذف بعد الـ commit فقط: لو فشل الـ commit يبقى الصف وملفه معًا.
    documents.remove_file(pharmacy, storage_key)
    return no_content()


def _send(pharmacy, document):
    path = documents.file_path(pharmacy, document)
    if not path.is_file():
        raise NotFound("Document file is missing.", code="DOCUMENT_FILE_MISSING")
    response = send_file(
        path,
        mimetype=document.content_type,
        as_attachment=True,
        download_name=document.original_filename,
        max_age=0,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# ----------------------------------------------------------------------------- pharmacists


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
        return ok([pharmacists.view(p) for p in rows])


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
        return created(pharmacists.view(pharmacist))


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
        pharmacist = pharmacists.update(session, pharmacy, str(pharmacist_id), changes, principal)
        session.refresh(pharmacist)
        return ok(pharmacists.view(pharmacist))


# ======== الأدمن
# حوكمة الصيدليات من الأدمن (§3.3 Pharmacy Governance).
#
# GET  /api/v1/admin/pharmacies                         القائمة مع فلتر الحالة والبحث
# GET  /api/v1/admin/pharmacies/summary                 عدد الصيدليات في كل حالة
# GET  /api/v1/admin/pharmacies/<id>                    التفاصيل + صاحب الحساب + الوثائق + الصيادلة + السجل
# GET  /api/v1/admin/pharmacies/<id>/documents/<d>/file تنزيل وثيقة للمراجعة
# POST /api/v1/admin/pharmacies/<id>/approve            PENDING_APPROVAL → ACTIVE  (review_token من التفاصيل)
# POST /api/v1/admin/pharmacies/<id>/reject             PENDING_APPROVAL → REJECTED  (سبب إلزامي)
# POST /api/v1/admin/pharmacies/<id>/suspend            ACTIVE → SUSPENDED           (سبب إلزامي)
# POST /api/v1/admin/pharmacies/<id>/reinstate          SUSPENDED → ACTIVE

admin = Blueprint("pharmacy_admin", __name__, url_prefix="/api/v1/admin/pharmacies")

_ADMIN_ACTIONS = ("approve", "reject", "suspend", "reinstate")


@admin.get("")
@require_auth("ADMIN")
def list_pharmacies():
    fields = Fields(request.args, allowed=("status", "q", "limit", "offset"))
    status = fields.choice("status", PHARMACY_STATUSES, required=False)
    query = fields.string("q", required=False, max_len=100)
    fields.raise_if_invalid()
    limit, offset = page_params()
    with database.transaction() as session:
        rows, total = pharmacies.admin_list(session, status=status, query=query, limit=limit, offset=offset)
        return page([pharmacies.owner_view(p) for p in rows], total=total, limit=limit, offset=offset)


@admin.get("/summary")
@require_auth("ADMIN")
def summary():
    with database.transaction() as session:
        return ok(pharmacies.status_counts(session))


def _owner_contact(owner_user_ref: str) -> dict | None:
    """بريد وهاتف حساب صاحب الصيدلية من auth-service (مالك الحسابات).

    None إن لم ترد auth: مراجعة الصيدلية واعتمادها لا يتوقفان على معلومة للعرض.
    """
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
                # يُرسل مع الاعتماد: يثبت أن الأدمن يعتمد ما يراه الآن بالضبط.
                "review_token": pharmacies.review_token_of(session, pharmacy),
                "documents": [documents.view(d) for d in documents.list_for(session, pharmacy)],
                "pharmacists": [
                    pharmacists.view(p) for p in pharmacists.list_for(session, pharmacy, include_inactive=True)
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
    return _send(pharmacy, document)


@admin.post("/<uuid:pharmacy_id>/<action>")
@require_auth("ADMIN")
def change_status(pharmacy_id, action):
    if action not in _ADMIN_ACTIONS:
        raise NotFound("The requested resource was not found.")
    principal = current_principal()
    reason_required = pharmacies.TRANSITIONS[action][3]
    body = json_body() if request.content_length else {}
    fields = Fields(body, allowed=("reason", "review_token") if action == "approve" else ("reason",))
    reason = read_reason(fields, required=reason_required)
    review_token = fields.string("review_token", min_len=64, max_len=64) if action == "approve" else None
    fields.raise_if_invalid()

    with database.transaction() as session:
        pharmacy = pharmacies.by_public_id(session, str(pharmacy_id), lock=True)
        pharmacies.change_status(
            session, pharmacy, action=action, reason=reason, principal=principal, review_token=review_token
        )
        session.refresh(pharmacy)
        return ok(pharmacies.owner_view(pharmacy))


# ======== المريض
# واجهات يراها المريض.
#
#     GET /api/v1/pharmacies                       دليل الصيدليات النشطة، الأقرب أولًا، مع بحث بالاسم والمدينة
#     GET /api/v1/pharmacies/nearby                أقرب 50 صيدلية نشطة يتوفر فيها الدواء المطلوب UC-PAT-03
#     GET /api/v1/pharmacies/nearby/alternatives   بدائل دواء بنفس التركيبة، من كل الصيدليات [قرار المستخدم]
#     GET /api/v1/pharmacies/<id>                  بيانات تواصل صيدلية نشطة وموقعها
#     GET /api/v1/pharmacies/<id>/medications      ما تعرضه صيدلية نشطة: أدويتها المتوفرة بأسعارها، بالتصنيف،
#                                                  وبدائل ما بحث عنه المريض إن لم يجده فيها
#
# الصيدلية غير المعتمدة لا تظهر للمرضى إطلاقًا — لا في البحث ولا بالرابط
# المباشر (قرار: الأدمن يعتمد قبل الظهور).

public = Blueprint("pharmacy_public", __name__, url_prefix="/api/v1/pharmacies")

_NEARBY_PARAMS = ("lat", "lng", "medication_id", "quantity")
_NEARBY_LIMIT = 50


@public.get("")
@require_auth("PATIENT", "ADMIN")
def directory():
    fields = Fields(request.args, allowed=("lat", "lng", "q", "limit", "offset"))
    latitude = fields.number("lat", required=False, minimum=-90, maximum=90)
    longitude = fields.number("lng", required=False, minimum=-180, maximum=180)
    query = fields.string("q", required=False, max_len=100)
    if (latitude is None) != (longitude is None) and not fields.errors:
        fields.errors["lat" if latitude is None else "lng"] = "lat and lng must be sent together."
    fields.raise_if_invalid()
    if longitude == -180:
        longitude = 180.0  # نفس الخط؛ MySQL يقبل (-180, 180] فقط.
    limit, offset = page_params(default_limit=20, max_limit=50)

    with database.transaction() as session:
        rows, total = pharmacies.directory(
            session, latitude=latitude, longitude=longitude, query=query, limit=limit, offset=offset
        )
        items = [{**pharmacies.public_view(pharmacy), "distance_km": distance} for pharmacy, distance in rows]
    return page(items, total=total, limit=limit, offset=offset)


@public.get("/nearby")
@require_auth("PATIENT", "ADMIN")
def nearby():
    fields = Fields(request.args, allowed=_NEARBY_PARAMS)
    latitude = fields.number("lat", minimum=-90, maximum=90)
    longitude = fields.number("lng", minimum=-180, maximum=180)
    if longitude == -180:
        longitude = 180.0  # نفس الخط؛ MySQL يقبل (-180, 180] فقط.
    medication_id = fields.uuid("medication_id")
    quantity = fields.integer("quantity", required=False, minimum=1, maximum=1000, default=1)
    fields.raise_if_invalid()

    with database.transaction() as session:
        found = pharmacies.nearest_offers(
            session,
            latitude=latitude,
            longitude=longitude,
            medication_ref=medication_id,
            quantity=quantity,
            limit=_NEARBY_LIMIT,
        )
        items = [
            {
                **pharmacies.public_view(pharmacy),
                "distance_km": distance,
                "offer": {
                    "unit_price": item.unit_price,
                    "currency": settings().currency,
                    "quantity": quantity,
                },
            }
            for item, pharmacy, distance in found
        ]

    return ok(
        {
            "items": items,
            "search": {"medication_id": medication_id, "quantity": quantity},
        }
    )


# كم صيدلية تُعرض مع كل بديل (الأقرب أولًا). العدد الكلي من جميع الصيدليات يُرسل معها.
_PHARMACIES_PER_ALTERNATIVE = 3


@public.get("/nearby/alternatives")
@require_auth("PATIENT", "ADMIN")
def nearby_alternatives():
    """[قرار المستخدم] بدائل دواء: نفس المواد وكمياتها ونفس الشكل، باسم أو شركة أخرى.

    مع كل بديل أقرب الصيدليات (حتى 3) التي تملكه الآن بالكمية المطلوبة، وعددها
    كلها. البدائل التي تتوفر بالكمية المطلوبة مرتبة حسب قرب أول صيدلية، ثم غير المتوفرة بترتيب
    الاسم: يعرف المريض أن له بديلًا ولو لم يتوفر حاليًا.
    """
    fields = Fields(request.args, allowed=("lat", "lng", "medication_id", "quantity"))
    latitude = fields.number("lat", minimum=-90, maximum=90)
    longitude = fields.number("lng", minimum=-180, maximum=180)
    if longitude == -180:
        longitude = 180.0
    medication_id = fields.uuid("medication_id")
    quantity = fields.integer("quantity", required=False, minimum=1, maximum=1000, default=1)
    fields.raise_if_invalid()

    response = InternalClient("medication").post("/internal/v1/medications/alternatives", json={"medication_id": medication_id})
    if response.status == 404:
        raise NotFound("Medication not found.", code="MEDICATION_NOT_FOUND")
    if not response.ok:
        raise DependencyUnavailable("Alternatives could not be loaded right now.")
    entry = response.data["items"][0]
    alternatives = entry["alternatives"]
    search = {"medication_id": medication_id, "quantity": quantity}
    if not alternatives:
        return ok({"medication": entry["medication"], "items": [], "search": search})

    near: dict[str, list[dict[str, Any]]] = {a["id"]: [] for a in alternatives}
    with database.transaction() as session:
        rows = pharmacies.offers_anywhere(
            session,
            medication_refs=list(near),
            latitude=latitude,
            longitude=longitude,
            quantity=quantity,
        )
        for item, pharmacy, distance in rows:
            near[item.medication_ref].append(
                {
                    **pharmacies.public_view(pharmacy),
                    "distance_km": distance,
                    "offer": {"unit_price": item.unit_price, "currency": settings().currency, "quantity": quantity},
                }
            )

    items = [
        {"medication": a, "pharmacies": near[a["id"]][:_PHARMACIES_PER_ALTERNATIVE], "pharmacies_total": len(near[a["id"]])}
        for a in alternatives
    ]
    # ترتيب ثابت: المتوفر بأقرب صيدلية أولًا، ثم الباقي بترتيب الكتالوج (الاسم).
    items.sort(key=lambda item: (0, item["pharmacies"][0]["distance_km"]) if item["pharmacies"] else (1, 0))
    return ok({"medication": entry["medication"], "items": items, "search": search})


# [قرار المستخدم] البحث الموحّد للمريض: كم صيدلية تُعرض مع كل دواء، وكم دواءً غير متوفر تُعرض بدائله.
_OFFERS_PER_MEDICATION = 3
_UNAVAILABLE_SHOWN = 5
_ALTERNATIVES_SHOWN = 3


def _offer_groups(rows: list[tuple[Any, Pharmacy, float | None]]) -> dict[str, dict[str, Any]]:
    """صفوف المخزون مجمّعة بالدواء: أقرب الصيدليات (أو الأرخص بلا موقع)، عددها، وأقل سعر."""
    currency = settings().currency
    groups: dict[str, dict[str, Any]] = {}
    for item, pharmacy, distance in rows:
        group = groups.setdefault(item.medication_ref, {"offers": [], "pharmacies_total": 0, "min_price": None})
        group["pharmacies_total"] += 1
        if group["min_price"] is None or item.unit_price < group["min_price"]:
            group["min_price"] = item.unit_price
        if len(group["offers"]) < _OFFERS_PER_MEDICATION:
            group["offers"].append(
                {**pharmacies.public_view(pharmacy), "distance_km": distance, "offer": {"unit_price": item.unit_price, "currency": currency}}
            )
    for group in groups.values():
        group["currency"] = currency
    return groups


@public.get("/search")
@require_auth("PATIENT", "ADMIN")
def unified_search():
    """[قرار المستخدم] بحث واحد في كل الصيدليات المسجلة: بالاسم التجاري، والمادة الفعالة، والشركة،
    وأسماء الصيدليات ومدنها.

        medications  الأدوية المطابقة المتوفرة الآن في صيدلية معتمدة واحدة على الأقل، بترتيب الكتالوج
                     (ما يبدأ بالكلمة أولًا)، ومع كل دواء أقرب 3 صيدليات فيها وعددها كلها وأقل سعر.
        unavailable  أول الأدوية المطابقة غير المتوفرة في أي صيدلية، ومع كل منها بدائله (نفس المادة
                     وكميتها والشكل) المتوفرة، فيعرضها المريض بشارة «دواء بديل».
        pharmacies   الصيدليات التي يطابق اسمها أو مدينتها أو عنوانها ما كُتب.

    موقع المريض (lat و lng) اختياري: معه الأقرب أولًا بالمسافة، وبدونه الأرخص أولًا. لا يُحفظ (BR-006).
    """
    fields = Fields(request.args, allowed=("q", "category", "lat", "lng", "limit"))
    query = fields.string("q", required=False, max_len=100)
    category = fields.string("category", required=False, max_len=24)
    latitude = fields.number("lat", required=False, minimum=-90, maximum=90)
    longitude = fields.number("lng", required=False, minimum=-180, maximum=180)
    limit = fields.integer("limit", required=False, minimum=1, maximum=30, default=20)
    if (latitude is None) != (longitude is None) and not fields.errors:
        fields.errors["lat" if latitude is None else "lng"] = "lat and lng must be sent together."
    if not fields.errors and not category and (not query or len(query) < 2):
        fields.errors["q"] = "Type at least two characters, or choose a category."
    fields.raise_if_invalid()
    if longitude == -180:
        longitude = 180.0

    criteria = {"active_only": True, "limit": 300}
    if query:
        criteria["q"] = query
    if category:
        criteria["category"] = category.upper()
    response = InternalClient("medication").post("/internal/v1/medications/search-ids", json=criteria)
    if not response.ok:
        raise DependencyUnavailable("The medication catalog could not be searched right now.")
    ids: list[str] = response.data.get("ids", [])

    with database.transaction() as session:
        groups = _offer_groups(pharmacies.offers_anywhere(session, medication_refs=ids, latitude=latitude, longitude=longitude))
        found_pharmacies = (
            pharmacies.directory(session, latitude=latitude, longitude=longitude, query=query, limit=3, offset=0)[0] if query else []
        )
        pharmacy_views = [{**pharmacies.public_view(p), "distance_km": d} for p, d in found_pharmacies]

    available = [ref for ref in ids if ref in groups]
    unavailable = [ref for ref in ids if ref not in groups][:_UNAVAILABLE_SHOWN] if query else []

    alternatives: dict[str, list[dict[str, Any]]] = {}
    if unavailable:
        answer = InternalClient("medication").post("/internal/v1/medications/alternatives", json={"medication_ids": unavailable})
        entries = answer.data.get("items", []) if answer.ok else []
        alt_refs = list(dict.fromkeys(a["id"] for entry in entries for a in entry["alternatives"]))
        with database.transaction() as session:
            alt_groups = _offer_groups(pharmacies.offers_anywhere(session, medication_refs=alt_refs, latitude=latitude, longitude=longitude))
        for entry in entries:
            alternatives[entry["medication"]["id"]] = [
                {"medication": a, **alt_groups[a["id"]]} for a in entry["alternatives"] if a["id"] in alt_groups
            ][:_ALTERNATIVES_SHOWN]

    medications = stock.medication_info_all(available[:limit] + unavailable)
    public = lambda ref: {k: medications[ref].get(k) for k in stock._MEDICATION_PUBLIC_FIELDS}  # noqa: E731
    return ok(
        {
            "query": query,
            "located": latitude is not None,
            "medications": [{"medication": public(ref), **groups[ref]} for ref in available[:limit] if ref in medications],
            "medications_total": len(available),
            "unavailable": [
                {"medication": public(ref), "alternatives": alternatives.get(ref, [])} for ref in unavailable if ref in medications
            ],
            "pharmacies": pharmacy_views,
        }
    )


@public.get("/<uuid:pharmacy_id>")
@require_auth()
def get_pharmacy(pharmacy_id):
    principal = current_principal()
    with database.transaction() as session:
        pharmacy = pharmacies.by_public_id(session, str(pharmacy_id))
    visible = pharmacy.status == ACTIVE or principal.is_admin or pharmacy.owner_user_ref == principal.user_ref
    if not visible:
        raise NotFound("Pharmacy not found.", code="PHARMACY_NOT_FOUND")
    return ok(pharmacies.public_view(pharmacy))


@public.get("/<uuid:pharmacy_id>/medications")
@require_auth("PATIENT")
def pharmacy_medications(pharmacy_id):
    """أدوية صيدلية نشطة كما يراها المريض: المتوفر الآن فقط، بسعره. الكميات لا تخرج (UC-PAT-02)."""
    fields = Fields(request.args, allowed=("q", "category", "limit", "offset"))
    query = fields.string("q", required=False, max_len=100)
    category = fields.string("category", required=False, max_len=24)
    fields.raise_if_invalid()
    limit, offset = page_params(default_limit=50, max_limit=100)

    with database.transaction() as session:
        pharmacy = pharmacies.by_public_id(session, str(pharmacy_id))
        if pharmacy.status != ACTIVE:
            raise NotFound("Pharmacy not found.", code="PHARMACY_NOT_FOUND")
        pharmacy_ref = pharmacy.public_id
        try:
            listed = stock.offers(
                session,
                pharmacy_ref=pharmacy_ref,
                query=query,
                category=category.upper() if category else None,
                limit=limit,
                offset=offset,
            )
        except DependencyUnavailable as exc:
            # الأسماء والتصنيفات من الكتالوج: بدونه لا تُبنى القائمة.
            raise DependencyUnavailable("The pharmacy's medications could not be loaded right now.") from exc

    result = {**listed, "limit": limit, "offset": offset}
    if query:
        # [قرار المستخدم] مع كل بحث بالاسم: بدائل ما يطابقه، المتوفرة هنا، غير المعروضة في النتيجة نفسها.
        shown = {item["medication"]["id"] for item in listed["items"]}
        try:
            result["alternatives"] = _alternatives_here(pharmacy_ref, query, exclude=shown)
        except DependencyUnavailable:
            result["alternatives"] = []
    return ok(result)


def _alternatives_here(pharmacy_ref: str, query: str, *, exclude: set[str] = frozenset()) -> list[dict[str, Any]]:
    """[قرار المستخدم] بدائل ما بحث عنه المريض (نفس التركيبة) المتوفرة في هذه الصيدلية.

    لكل دواء يطابق النص (حتى خمسة): {"medication": الدواء، "offers": بدائله المتوفرة هنا بأسعارها}.
    الواجهة تعرضها تحت الدواء نفسه إن كان في النتيجة، وإلا تحت «بدل … (غير متوفر هنا)».
    البديل يظهر مرة واحدة ولو كان بديلًا لأكثر من دواء مطابق، ولا يظهر ما في النتيجة نفسها (exclude).
    إن تعذّر السؤال تبقى القائمة فارغة: نتيجة البحث نفسها صحيحة بلا البدائل.
    """
    response = InternalClient("medication").post("/internal/v1/medications/alternatives", json={"q": query})
    if not response.ok:
        return []
    groups = response.data.get("items", [])
    ids = list(dict.fromkeys(a["id"] for group in groups for a in group["alternatives"]))[:100]
    if not ids:
        return []
    with database.transaction() as session:
        listed = stock.offers(
            session, pharmacy_ref=pharmacy_ref, query=None, category=None, medication_refs=ids, limit=100, offset=0
        )
    offered = {offer["medication"]["id"]: offer for offer in listed["items"]}
    shown: set[str] = set(exclude)
    result = []
    for group in groups:
        offers = [offered[a["id"]] for a in group["alternatives"] if a["id"] in offered and a["id"] not in shown]
        shown.update(offer["medication"]["id"] for offer in offers)
        if offers:
            result.append({"medication": group["medication"], "offers": offers})
    return result


# ======== المسارات الداخلية
# واجهات داخلية للخدمات الأخرى (X-Internal-Token).
#
# GET  /internal/v1/pharmacies/by-owner/<user_ref>   الـ tenant لصاحب الـ token (medplat.security)
# POST /internal/v1/pharmacies/lookup                بيانات صيدليات بالمعرّفات (order-service)

internal = Blueprint("pharmacy_internal", __name__, url_prefix="/internal/v1/pharmacies")


@internal.get("/by-owner/<uuid:user_ref>")
@require_internal
def by_owner(user_ref):
    with database.transaction() as session:
        pharmacy = pharmacies.by_owner(session, str(user_ref))
    if pharmacy is None:
        raise NotFound("No pharmacy for this user.", code="PHARMACY_PROFILE_NOT_FOUND")
    return ok({"id": pharmacy.public_id, "status": pharmacy.status, "name": pharmacy.name})


@internal.post("/lookup")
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
