from datetime import time, timedelta
from decimal import Decimal

from flask import Blueprint

from app import records, schedules
from app.config import settings
from app.models import database
from app.timeline import local_today, valid_timezone
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body
from medplat.web import Conflict, created, ok, ValidationFailed

schedule_routes = Blueprint("health_schedules", __name__, url_prefix="/api/v1/health")


def _read_days(fields: Fields) -> list[int]:
    days: list[int] = []
    for index, raw in enumerate(fields.items("days_of_week", max_items=7)):
        if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 7:
            fields.errors[f"days_of_week[{index}]"] = "Must be an integer from 1 (Monday) to 7 (Sunday)."
        elif raw in days:
            fields.errors[f"days_of_week[{index}]"] = "Duplicate day."
        else:
            days.append(raw)
    return sorted(days)


def _read_times(fields: Fields) -> list[tuple[time, Decimal]]:
    times: list[tuple[time, Decimal]] = []
    for index, raw in enumerate(fields.items("times", max_items=12)):
        child = fields.nested(f"times[{index}]", raw, allowed=("time", "dose_amount"))
        if child is None:
            continue
        at = child.time_of_day("time")
        amount = child.decimal("dose_amount", minimum=Decimal("0.01"), maximum=Decimal("1000"))
        fields.absorb(child)
        if at is not None and any(at == t for t, _ in times):
            fields.errors[f"times[{index}].time"] = "Duplicate time."
        elif at is not None and amount is not None:
            times.append((at, amount))
    return sorted(times)


@schedule_routes.post("/medications/<uuid:med_id>/schedules")
@require_auth("PATIENT")
def create_schedule(med_id):
    principal = current_principal()
    fields = Fields(
        json_body(),
        allowed=("start_date", "end_date", "timezone", "days_of_week", "times", "instructions", "replaces"),
    )
    replaces = fields.uuid("replaces", required=False)
    start_date = fields.date("start_date", required=False) or local_today()
    end_date = fields.date("end_date", required=False)
    tz = fields.string("timezone", required=False, max_len=64) or settings().default_timezone
    instructions = fields.string("instructions", required=False, max_len=500)
    if not valid_timezone(tz):
        fields.errors["timezone"] = "Must be a valid IANA time zone, e.g. Asia/Amman."
    if end_date and end_date < start_date:
        fields.errors["end_date"] = "Must not be before the start date."
    if start_date < local_today() - timedelta(days=7):
        fields.errors["start_date"] = "Must not be more than 7 days in the past."

    days = _read_days(fields)
    times = _read_times(fields)
    fields.raise_if_invalid()

    with database.transaction() as session:
        med = records.get_patient_medication(session, principal.user_ref, str(med_id), lock=True)
        if replaces:
            old, owner = schedules.get_schedule_by_id(session, principal.user_ref, str(replaces), lock=True)
            if owner.id != med.id or old.status not in schedules.OPEN:
                raise Conflict("Only this medication's open schedule can be replaced.", code="SCHEDULE_STATE_CONFLICT")
            schedules.change_schedule(session, old, med, status="ENDED", end_date=None, instructions=None, principal=principal)
        schedule = schedules.create_schedule(
            session,
            med=med,
            start_date=start_date,
            end_date=end_date,
            timezone=tz,
            days=days,
            times=times,
            instructions=instructions,
            principal=principal,
        )
        session.refresh(schedule)
        saved_times = schedules.times_of(session, [schedule.id])[schedule.id]
        return created(schedules.format_schedule(schedule, days, saved_times))


@schedule_routes.patch("/schedules/<uuid:schedule_id>")
@require_auth("PATIENT")
def update_schedule(schedule_id):
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=("status", "end_date", "instructions", "replace_open"))
    status = fields.choice("status", ("ACTIVE", "PAUSED", "ENDED", "DISMISSED"), required=False)
    end_date = fields.date("end_date", required=False)
    instructions = fields.string("instructions", required=False, max_len=500)
    replace_open = fields.boolean("replace_open", required=False, default=False)
    fields.raise_if_invalid()
    if not ({"status", "end_date", "instructions"} & set(body)):
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})
    with database.transaction() as session:
        schedule, med = schedules.get_schedule_by_id(session, principal.user_ref, str(schedule_id), lock=True)
        schedules.change_schedule(
            session,
            schedule,
            med,
            status=status,
            end_date=end_date,
            instructions=instructions,
            principal=principal,
            replace_open=bool(replace_open),
        )
        session.refresh(schedule)
        days = schedules.days_of(session, [schedule.id])[schedule.id]
        times = schedules.times_of(session, [schedule.id])[schedule.id]
        return ok(schedules.format_schedule(schedule, days, times))
