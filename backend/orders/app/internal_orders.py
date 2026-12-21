from flask import Blueprint

from app import orders
from app.config import settings
from app.models import database
from medplat.internal import require_internal
from medplat.validation import Fields, json_body
from medplat.web import ok

internal = Blueprint("orders_internal", __name__, url_prefix="/internal/v1/orders")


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
