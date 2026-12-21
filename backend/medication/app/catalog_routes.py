from flask import Blueprint, request

from app import catalog
from app.models import CATEGORIES, database, DOSAGE_FORMS
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, page_params
from medplat.web import Forbidden, ok, page

public = Blueprint("medications", __name__, url_prefix="/api/v1/medications")
_SEARCH_PARAMS = ("q", "dosage_form", "category", "include_inactive", "with_alternatives", "status", "low_stock", "limit", "offset")


def _sees_stock(principal) -> bool:
    return principal.role in ("ADMIN", "PHARMACY")


@public.get("")
@require_auth()
def search_medications():
    principal = current_principal()
    fields = Fields(request.args, allowed=_SEARCH_PARAMS)
    query = fields.string("q", required=False, max_len=100)
    dosage_form = fields.choice("dosage_form", DOSAGE_FORMS, required=False)
    category = fields.choice("category", CATEGORIES, required=False)
    include_inactive = fields.boolean("include_inactive", required=False, default=False)
    with_alternatives = fields.boolean("with_alternatives", required=False, default=False)
    status = fields.choice("status", ("ACTIVE", "INACTIVE"), required=False)
    low_stock = fields.boolean("low_stock", required=False, default=False)
    fields.raise_if_invalid()
    if (include_inactive or status or low_stock) and not principal.is_admin:
        raise Forbidden("Only administrators can list inactive medications or filter by stock.")

    limit, offset = page_params()
    items, total = catalog.search_medications(
        query=query,
        dosage_form=dosage_form,
        category=category,
        include_inactive=bool(include_inactive) or status == "INACTIVE",
        limit=limit,
        offset=offset,
        status=status,
        low_stock=bool(low_stock),
    )
    views = [catalog.to_view(m, include_status=principal.is_admin, include_stock=_sees_stock(principal)) for m in items]
    if with_alternatives:
        with database.transaction() as session:
            found = catalog.alternatives_of(session, items)
        for view, medication in zip(views, items):
            view["alternatives"] = [catalog.to_view(m, include_stock=_sees_stock(principal)) for m in found.get(medication.public_id, [])]
    return page(views, total=total, limit=limit, offset=offset)


@public.get("/categories")
@require_auth()
def list_categories():
    counts = catalog.category_counts()
    return ok([{"category": category, "medications": counts.get(category, 0)} for category in CATEGORIES])


@public.get("/<uuid:medication_id>")
@require_auth()
def get_medication(medication_id):
    principal = current_principal()
    medication = catalog.get_medication_by_id(str(medication_id), include_inactive=principal.is_admin)
    return ok(catalog.to_view(medication, include_status=principal.is_admin, include_stock=_sees_stock(principal)))


@public.get("/<uuid:medication_id>/alternatives")
@require_auth()
def get_alternatives(medication_id):
    principal = current_principal()
    medication, alternatives = catalog.alternatives(str(medication_id), include_inactive=principal.is_admin)
    return ok(
        {
            "medication": catalog.to_view(medication, include_status=principal.is_admin),
            "items": [catalog.to_view(m) for m in alternatives],
        }
    )
