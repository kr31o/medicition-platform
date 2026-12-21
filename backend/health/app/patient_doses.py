from datetime import datetime, time, timedelta

from flask import Blueprint, request
from sqlalchemy.exc import IntegrityError

from app import doses
from app.config import settings
from app.models import database
from app.timeline import local_to_utc, local_today
from medplat.db import is_duplicate_key
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params
from medplat.web import Conflict, created, ok, page

dose_routes = Blueprint("health_doses", __name__, url_prefix="/api/v1/health")

_MAX_RANGE_DAYS = 366


def _history_range(fields: Fields, *, default_days: int) -> tuple[datetime, datetime]:
    tz = settings().default_timezone
    end_day = fields.date("to", required=False) or local_today()
    start_day = fields.date("from", required=False) or end_day - timedelta(days=default_days - 1)
    if start_day > end_day:
        fields.errors["from"] = "Must not be after 'to'."
    elif (end_day - start_day).days >= _MAX_RANGE_DAYS:
        fields.errors["from"] = f"The range must not exceed {_MAX_RANGE_DAYS} days."
    return local_to_utc(start_day, time(0), tz), local_to_utc(end_day + timedelta(days=1), time(0), tz)


@dose_routes.get("/doses")
@require_auth("PATIENT")
def day_doses():
    fields = Fields(request.args, allowed=("date",))
    day = fields.date("date", required=False) or local_today()
    fields.raise_if_invalid()
    with database.transaction() as session:
        return ok({"date": day, "doses": doses.day_view(session, current_principal().user_ref, day)})


@dose_routes.post("/doses")
@require_auth("PATIENT")
def record_dose():
    principal = current_principal()
    fields = Fields(json_body(), allowed=("dose_time_id", "scheduled_date", "status", "taken_at", "note"))
    dose_time_id = fields.uuid("dose_time_id")
    scheduled_date = fields.date("scheduled_date")
    status = fields.choice("status", ("TAKEN", "SKIPPED"))
    taken_at = fields.datetime_utc("taken_at", required=False)
    note = fields.string("note", required=False, max_len=255)
    if taken_at is not None and status == "SKIPPED":
        fields.errors["taken_at"] = "Only a taken dose has a taken time."
    fields.raise_if_invalid()

    def attempt():
        with database.transaction() as session:
            log = doses.record(
                session,
                principal=principal,
                dose_time_public_id=dose_time_id,
                scheduled_date=scheduled_date,
                status=status,
                taken_at=taken_at,
                note=note,
            )
            session.refresh(log)
            return doses.log_view(log)

    try:
        return created(attempt())
    except IntegrityError as exc:
        if not is_duplicate_key(exc, "uq_dose_logs_identity"):
            raise
    try:
        return created(attempt())
    except IntegrityError as exc:
        raise Conflict("This dose was already recorded.", code="DOSE_ALREADY_RECORDED") from exc


@dose_routes.get("/doses/history")
@require_auth("PATIENT")
def dose_history():
    fields = Fields(request.args, allowed=("from", "to", "limit", "offset"))
    start, end = _history_range(fields, default_days=30)
    fields.raise_if_invalid()
    limit, offset = page_params()
    with database.transaction() as session:
        items, total = doses.history(session, current_principal().user_ref, start, end, limit=limit, offset=offset)
    return page(items, total=total, limit=limit, offset=offset)
