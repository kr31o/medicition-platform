"""واجهات health-service — كلها للمريض على بياناته فقط (FR-HLT-13).

    GET   /api/v1/health/medications                      أدويتي بعد الصرف          FR-HLT-01، FR-PAT-05
    GET   /api/v1/health/medications/<id>                 دواء + مصادره + جداوله    FR-HLT-02/15
    PATCH /api/v1/health/medications/<id>                 الحد الأدنى، إيقاف/تفعيل   FR-HLT-04
    POST  /api/v1/health/medications/<id>/schedules       جدول جرعات جديد           FR-HLT-05/07/08
    PATCH /api/v1/health/schedules/<id>                   إيقاف مؤقت/استئناف/إنهاء  FR-HLT-06
                                                          وتفعيل جدول الصيدلي المقترح أو تجاهله [قرار المستخدم]
    GET   /api/v1/health/doses?date=YYYY-MM-DD            جرعات يوم                  UC-HLT-03
    POST  /api/v1/health/doses                            تسجيل جرعة                 FR-HLT-09/11
    GET   /api/v1/health/doses/history?from=&to=          سجل الجرعات                FR-HLT-13
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from flask import Blueprint, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import doses, records, schedules
from app.config import settings
from app.models import database, PatientMedication
from app.timeline import local_to_utc, utc_to_local_date, valid_timezone
from medplat.db import is_duplicate_key
from medplat.web import Conflict, created, ok, page, ValidationFailed
from medplat.security import current_principal, require_auth
from medplat.util import utc_now
from medplat.validation import Fields, json_body, page_params

health = Blueprint("health", __name__, url_prefix="/api/v1/health")

_MAX_RANGE_DAYS = 366


def _today() -> date:
    return utc_to_local_date(utc_now(), settings().default_timezone)


def _range(fields: Fields, *, default_days: int) -> tuple[datetime, datetime]:
    """from/to تاريخان محليان (بالمنطقة الافتراضية)، و to شامل."""
    tz = settings().default_timezone
    end_day = fields.date("to", required=False) or _today()
    start_day = fields.date("from", required=False) or end_day - timedelta(days=default_days - 1)
    if start_day > end_day:
        fields.errors["from"] = "Must not be after 'to'."
    elif (end_day - start_day).days >= _MAX_RANGE_DAYS:
        fields.errors["from"] = f"The range must not exceed {_MAX_RANGE_DAYS} days."
    return local_to_utc(start_day, time(0), tz), local_to_utc(end_day + timedelta(days=1), time(0), tz)


# ----------------------------------------------------------------------------- medications


@health.get("/medications")
@require_auth("PATIENT")
def list_medications():
    fields = Fields(request.args, allowed=("status",))
    status = fields.choice("status", ("ACTIVE", "STOPPED"), required=False)
    fields.raise_if_invalid()
    principal = current_principal()
    with database.transaction() as session:
        statement = select(PatientMedication).where(PatientMedication.patient_user_ref == principal.user_ref)
        if status:
            statement = statement.where(PatientMedication.status == status)
        meds = list(session.scalars(statement.order_by(PatientMedication.brand_name)).all())
        opened = records.open_schedules(session, [m.id for m in meds])
        proposed = records.proposed_counts(session, [m.id for m in meds])
        return ok([records.view(m, open_schedule=opened.get(m.id), proposed=proposed.get(m.id, 0)) for m in meds])


@health.get("/medications/<uuid:med_id>")
@require_auth("PATIENT")
def get_medication(med_id):
    principal = current_principal()
    with database.transaction() as session:
        med = records.load(session, principal.user_ref, str(med_id))
        opened = records.open_schedules(session, [med.id])
        proposed = records.proposed_counts(session, [med.id])
        return ok(
            {
                **records.view(med, open_schedule=opened.get(med.id), proposed=proposed.get(med.id, 0)),
                "acquisitions": [records.acquisition_view(a) for a in records.acquisitions(session, med)],
                "schedules": schedules.for_medication(session, med),
            }
        )


@health.patch("/medications/<uuid:med_id>")
@require_auth("PATIENT")
def update_medication(med_id):
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=("min_quantity", "status"))
    min_quantity = fields.decimal("min_quantity", required=False, minimum=Decimal("0"), maximum=Decimal("100000"))
    status = fields.choice("status", ("ACTIVE", "STOPPED"), required=False)
    fields.raise_if_invalid()
    if not ({"min_quantity", "status"} & set(body)):
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})

    with database.transaction() as session:
        med = records.load(session, principal.user_ref, str(med_id), lock=True)
        if "min_quantity" in body:
            # null صريح يلغي الحد الأدنى.
            med.min_quantity = min_quantity
        if status and status != med.status:
            med.status = status
            if status == "STOPPED":
                opened = records.open_schedules(session, [med.id]).get(med.id)
                if opened is not None:
                    schedules.change(session, opened, med, status="ENDED", end_date=None, instructions=None, principal=principal)
        session.flush()
        session.refresh(med)
        opened = records.open_schedules(session, [med.id])
        return ok(records.view(med, open_schedule=opened.get(med.id)))


# ----------------------------------------------------------------------------- schedules


@health.post("/medications/<uuid:med_id>/schedules")
@require_auth("PATIENT")
def create_schedule(med_id):
    principal = current_principal()
    fields = Fields(json_body(), allowed=("start_date", "end_date", "timezone", "days_of_week", "times", "instructions", "replaces"))
    # [قرار المستخدم] تعديل المواعيد: الجدول المفتوح المذكور يُنهى اليوم، ويبدأ الجديد مكانه.
    replaces = fields.uuid("replaces", required=False)
    start_date = fields.date("start_date", required=False) or _today()
    end_date = fields.date("end_date", required=False)
    tz = fields.string("timezone", required=False, max_len=64) or settings().default_timezone
    instructions = fields.string("instructions", required=False, max_len=500)
    if not valid_timezone(tz):
        fields.errors["timezone"] = "Must be a valid IANA time zone, e.g. Asia/Amman."
    if end_date and end_date < start_date:
        fields.errors["end_date"] = "Must not be before the start date."
    if start_date < _today() - timedelta(days=7):
        fields.errors["start_date"] = "Must not be more than 7 days in the past."

    days: list[int] = []
    for index, raw in enumerate(fields.items("days_of_week", max_items=7)):
        if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 7:
            fields.errors[f"days_of_week[{index}]"] = "Must be an integer from 1 (Monday) to 7 (Sunday)."
        elif raw in days:
            fields.errors[f"days_of_week[{index}]"] = "Duplicate day."
        else:
            days.append(raw)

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
    fields.raise_if_invalid()

    with database.transaction() as session:
        med = records.load(session, principal.user_ref, str(med_id), lock=True)
        if replaces:
            old, owner = schedules.load(session, principal.user_ref, str(replaces), lock=True)
            if owner.id != med.id or old.status not in schedules.OPEN:
                raise Conflict("Only this medication's open schedule can be replaced.", code="SCHEDULE_STATE_CONFLICT")
            schedules.change(session, old, med, status="ENDED", end_date=None, instructions=None, principal=principal)
        schedule = schedules.create(
            session,
            med=med,
            start_date=start_date,
            end_date=end_date,
            timezone=tz,
            days=sorted(days),
            times=sorted(times),
            instructions=instructions,
            principal=principal,
        )
        session.refresh(schedule)
        return created(schedules.view(schedule, sorted(days), schedules.times_of(session, [schedule.id])[schedule.id]))


@health.patch("/schedules/<uuid:schedule_id>")
@require_auth("PATIENT")
def update_schedule(schedule_id):
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=("status", "end_date", "instructions", "replace_open"))
    status = fields.choice("status", ("ACTIVE", "PAUSED", "ENDED", "DISMISSED"), required=False)
    end_date = fields.date("end_date", required=False)
    instructions = fields.string("instructions", required=False, max_len=500)
    # تفعيل جدول مقترح ولدواء جدول مفتوح: true يُنهي المفتوح ويفعّل المقترح مكانه.
    replace_open = fields.boolean("replace_open", required=False, default=False)
    fields.raise_if_invalid()
    if not ({"status", "end_date", "instructions"} & set(body)):
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})
    with database.transaction() as session:
        schedule, med = schedules.load(session, principal.user_ref, str(schedule_id), lock=True)
        schedules.change(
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
        return ok(
            schedules.view(
                schedule, schedules.days_of(session, [schedule.id])[schedule.id], schedules.times_of(session, [schedule.id])[schedule.id]
            )
        )


# ----------------------------------------------------------------------------- doses


@health.get("/doses")
@require_auth("PATIENT")
def day_doses():
    fields = Fields(request.args, allowed=("date",))
    day = fields.date("date", required=False) or _today()
    fields.raise_if_invalid()
    with database.transaction() as session:
        return ok({"date": day, "doses": doses.day_view(session, current_principal().user_ref, day)})


@health.post("/doses")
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
    # سبقنا تسجيل آخر لنفس الجرعة. إن كان النظام علّمها MISSED للتو فالمحاولة
    # الثانية تصححها؛ وإن سجلها المريض من جهاز آخر فستُرفض بـ 409.
    try:
        return created(attempt())
    except IntegrityError as exc:
        raise Conflict("This dose was already recorded.", code="DOSE_ALREADY_RECORDED") from exc


@health.get("/doses/history")
@require_auth("PATIENT")
def dose_history():
    fields = Fields(request.args, allowed=("from", "to", "limit", "offset"))
    start, end = _range(fields, default_days=30)
    fields.raise_if_invalid()
    limit, offset = page_params()
    with database.transaction() as session:
        items, total = doses.history(session, current_principal().user_ref, start, end, limit=limit, offset=offset)
    return page(items, total=total, limit=limit, offset=offset)
