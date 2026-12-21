from __future__ import annotations

from flask import request, send_file

from app import orders, prescriptions
from app.config import settings
from app.models import database, ORDER_STATUSES
from medplat.validation import Fields, json_body


def read_order_statuses(fields: Fields) -> tuple[str, ...] | None:
    raw = fields.string("status", required=False, max_len=120)
    if not raw:
        return None
    statuses = tuple(dict.fromkeys(part.strip().upper() for part in raw.split(",") if part.strip()))
    unknown = [s for s in statuses if s not in ORDER_STATUSES]
    if unknown:
        fields.errors["status"] = f"Unknown status: {', '.join(unknown)}."
    return statuses


def read_reason(required: bool) -> str | None:
    body = json_body() if request.content_length else {}
    fields = Fields(body, allowed=("reason",))
    reason = fields.string("reason", required=required, min_len=3, max_len=500)
    fields.raise_if_invalid()
    return reason


def order_details(order, audience: str):
    with database.transaction() as session:
        rows = orders.history(session, order)
    return {**orders.order_view(order, audience=audience), "history": [orders.history_view(h) for h in rows]}


def read_order_lines(fields: Fields) -> list[tuple[str, int]]:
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


def send_prescription_file(order):
    path, meta = prescriptions.prescription_file(order)
    response = send_file(path, mimetype=meta.content_type, as_attachment=False, download_name=meta.original_filename, max_age=0)
    response.headers["Cache-Control"] = "no-store"
    return response
