"""جداول الجرعات (FR-HLT-05..08، UC-HLT-02).

الجدول **لا يُعدَّل** في أيامه وأوقاته بعد إنشائه: تغيير "8 صباحًا" إلى
"9 صباحًا" على جدول له سجل جرعات سيجعل سجل الأمس يشير إلى وقت لم يكن.
لتغيير المواعيد يُنهى الجدول ويُنشأ جديد، فيبقى التاريخ صادقًا. المسموح
تعديله: الحالة (إيقاف مؤقت، استئناف، إنهاء)، تاريخ النهاية، والملاحظات.

[قرار المستخدم] جدول الصيدلي: يكتب الصيدلي المواعيد مع الصرف، فيصير الجدول **فعّالًا فورًا**
(propose ثم activate=True): يذكّر المريض من أول جرعة، ويستبدل جدولًا مفتوحًا سابقًا للدواء نفسه،
والمريض يعدّله أو يوقفه من «أدويتي». الجداول المقترحة (PROPOSED) من نسخ سابقة تبقى تنتظر تفعيله:
التفعيل يبدأها من اليوم بالمدة نفسها، وإن كان للدواء جدول مفتوح فالمريض يختار (replace_open).
"""

from __future__ import annotations

import logging
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Acquisition, DosageSchedule, DoseTime, OutboxEvent, PatientMedication, ScheduleDay
from app.timeline import ScheduleShape, utc_to_local_date
from medplat.db import is_duplicate_key
from medplat.web import ApiError, Conflict, NotFound
from medplat.util import plain_decimal, utc_now
from medplat.events import record_event
from medplat.security import Principal, actor_of

logger = logging.getLogger(__name__)

# الحالة → الانتقالات المسموحة منها
STATUS_TRANSITIONS = {
    "PROPOSED": ("ACTIVE", "DISMISSED"),
    "ACTIVE": ("PAUSED", "ENDED"),
    "PAUSED": ("ACTIVE", "ENDED"),
    "ENDED": (),
    "DISMISSED": (),
}
CLOSED = ("ENDED", "DISMISSED")
OPEN = ("ACTIVE", "PAUSED")


def shape_of(schedule: DosageSchedule, days: list[int]) -> ScheduleShape:
    return ScheduleShape(schedule.start_date, schedule.end_date, schedule.timezone, frozenset(days))


def days_of(session: Session, schedule_ids: list[int]) -> dict[int, list[int]]:
    result: dict[int, list[int]] = {sid: [] for sid in schedule_ids}
    if schedule_ids:
        for row in session.scalars(select(ScheduleDay).where(ScheduleDay.schedule_id.in_(schedule_ids))).all():
            result[row.schedule_id].append(row.day_of_week)
    return {sid: sorted(days) for sid, days in result.items()}


def times_of(session: Session, schedule_ids: list[int]) -> dict[int, list[DoseTime]]:
    result: dict[int, list[DoseTime]] = {sid: [] for sid in schedule_ids}
    if schedule_ids:
        rows = session.scalars(
            select(DoseTime).where(DoseTime.schedule_id.in_(schedule_ids)).order_by(DoseTime.time_of_day)
        ).all()
        for row in rows:
            result[row.schedule_id].append(row)
    return result


def view(schedule: DosageSchedule, days: list[int], times: list[DoseTime]) -> dict[str, Any]:
    return {
        "id": schedule.public_id,
        "status": schedule.status,
        "start_date": schedule.start_date,
        "end_date": schedule.end_date,
        "timezone": schedule.timezone,
        "instructions": schedule.instructions,
        # من كتب الجدول: المريض بنفسه، أو الصيدلي اقتراحًا (proposed_by اسم الصيدلية).
        "source": "PHARMACY" if schedule.proposed_by else "PATIENT",
        "proposed_by": schedule.proposed_by,
        "days_of_week": days,
        "times": [
            {"id": t.public_id, "time": t.time_of_day, "dose_amount": plain_decimal(t.dose_amount)} for t in times
        ],
        "created_at": schedule.created_at,
        "updated_at": schedule.updated_at,
    }


def for_medication(session: Session, med: PatientMedication) -> list[dict[str, Any]]:
    rows = list(
        session.scalars(
            select(DosageSchedule).where(DosageSchedule.patient_medication_id == med.id).order_by(DosageSchedule.id.desc())
        ).all()
    )
    ids = [r.id for r in rows]
    days, times = days_of(session, ids), times_of(session, ids)
    return [view(r, days[r.id], times[r.id]) for r in rows]


def load(session: Session, patient_user_ref: str, public_id: str, *, lock: bool = False) -> tuple[DosageSchedule, PatientMedication]:
    statement = (
        select(DosageSchedule, PatientMedication)
        .join(PatientMedication, PatientMedication.id == DosageSchedule.patient_medication_id)
        .where(DosageSchedule.public_id == public_id, PatientMedication.patient_user_ref == patient_user_ref)
    )
    if lock:
        statement = statement.with_for_update(of=DosageSchedule)
    row = session.execute(statement).first()
    if row is None:
        raise NotFound("Schedule not found.", code="SCHEDULE_NOT_FOUND")
    return row[0], row[1]


def create(
    session: Session,
    *,
    med: PatientMedication,
    start_date: date,
    end_date: date | None,
    timezone: str,
    days: list[int],
    times: list[tuple[time, Decimal]],
    instructions: str | None,
    principal: Principal,
) -> DosageSchedule:
    if med.status != "ACTIVE":
        raise Conflict("This medication is stopped. Reactivate it first.", code="PATIENT_MEDICATION_STOPPED")
    now = utc_now()
    schedule = DosageSchedule(
        patient_medication_id=med.id,
        status="ACTIVE",
        start_date=start_date,
        end_date=end_date,
        timezone=timezone,
        instructions=instructions,
        active_since=now,
    )
    session.add(schedule)
    try:
        session.flush()
    except IntegrityError as exc:
        if is_duplicate_key(exc, "uq_dosage_schedules_open_slot"):
            raise Conflict(
                "This medication already has an open schedule. End it before creating a new one.",
                code="SCHEDULE_ALREADY_OPEN",
            ) from exc
        raise
    session.add_all([ScheduleDay(schedule_id=schedule.id, day_of_week=d) for d in days])
    session.add_all([DoseTime(schedule_id=schedule.id, time_of_day=t, dose_amount=a) for t, a in times])
    session.flush()
    record_event(
        session,
        OutboxEvent,
        event_type="DosageScheduleCreated",
        aggregate_type="DOSAGE_SCHEDULE",
        aggregate_id=schedule.public_id,
        payload={
            "schedule_ref": schedule.public_id,
            "patient_medication_ref": med.public_id,
            "patient_user_ref": med.patient_user_ref,
            "days_of_week": days,
            "times_per_day": len(times),
            "actor": actor_of(principal),
        },
    )
    return schedule


def _finalize_due(session: Session, schedule: DosageSchedule, med: PatientMedication, now) -> int:
    from datetime import timedelta

    from app.config import settings
    from app.models import DoseLog
    from app.timeline import occurrences

    start = max(schedule.active_since, now - timedelta(hours=settings().missed_lookback_hours))
    times = list(session.scalars(select(DoseTime).where(DoseTime.schedule_id == schedule.id)).all())
    if not times:
        return 0
    days = days_of(session, [schedule.id])[schedule.id]
    by_id = {t.id: t for t in times}
    due = list(occurrences(shape_of(schedule, days), [(t.id, t.time_of_day) for t in times], start, now))
    if not due:
        return 0
    logged = {
        (row.dose_time_id, row.scheduled_date)
        for row in session.execute(
            select(DoseLog.dose_time_id, DoseLog.scheduled_date).where(
                DoseLog.dose_time_id.in_(by_id), DoseLog.scheduled_at >= start
            )
        ).all()
    }
    marked = 0
    for occ in due:
        if (occ.dose_time_id, occ.scheduled_date) in logged:
            continue
        try:
            with session.begin_nested():
                session.add(
                    DoseLog(
                        dose_time_id=occ.dose_time_id,
                        patient_user_ref=med.patient_user_ref,
                        scheduled_date=occ.scheduled_date,
                        scheduled_at=occ.scheduled_at,
                        status="MISSED",
                        source="SYSTEM",
                        dose_amount=by_id[occ.dose_time_id].dose_amount,
                        taken_at=None,
                        recorded_at=now,
                    )
                )
            marked += 1
        except IntegrityError:
            continue
    return marked


def change(
    session: Session,
    schedule: DosageSchedule,
    med: PatientMedication,
    *,
    status: str | None,
    end_date: date | None,
    instructions: str | None,
    principal: Principal | None,
    replace_open: bool = False,
) -> DosageSchedule:
    if schedule.status in CLOSED:
        raise Conflict("An ended schedule cannot be changed.", code="SCHEDULE_ENDED")
    from_status = schedule.status
    now = utc_now()
    if status and status != schedule.status:
        if status not in STATUS_TRANSITIONS[schedule.status]:
            raise Conflict(
                f"Cannot change a {schedule.status} schedule to {status}.",
                code="SCHEDULE_STATE_CONFLICT",
            )
        if from_status == "PROPOSED" and status == "ACTIVE":
            _activate_proposal(session, schedule, med, now, replace_open=replace_open, principal=principal)
        if status in ("PAUSED", "ENDED") and from_status in OPEN:
            # يُغلق ما استحق قبل التوقف: جرعة حان وقتها ولم تُسجَّل تصبح فائتة الآن.
            # بعد الاستئناف يبدأ active_since من جديد، فلولا هذا لنجت هذه الجرعات
            # من التعليم بالفوات إلى الأبد وبدا السجل أنظف مما هو. المريض
            # يستطيع تصحيحها إلى "مأخوذة" ضمن نافذة التأخير كأي جرعة فائتة.
            _finalize_due(session, schedule, med, now)
        schedule.status = status
        if status == "ACTIVE":
            schedule.active_since = now
        if status == "ENDED":
            today = utc_to_local_date(now, schedule.timezone)
            if schedule.end_date is None or schedule.end_date > today:
                schedule.end_date = max(today, schedule.start_date)
    if end_date is not None and schedule.status != "ENDED":
        if end_date < schedule.start_date:
            raise ApiError(
                "Request validation failed.",
                code="VALIDATION_ERROR",
                status=422,
                details={"end_date": "Must not be before the start date."},
            )
        schedule.end_date = end_date
    if instructions is not None:
        schedule.instructions = instructions
    try:
        session.flush()
    except IntegrityError as exc:
        if is_duplicate_key(exc, "uq_dosage_schedules_open_slot"):
            raise Conflict(
                "This medication already has an open schedule. End it before creating a new one.",
                code="SCHEDULE_ALREADY_OPEN",
            ) from exc
        raise
    if schedule.status != from_status:
        record_event(
            session,
            OutboxEvent,
            event_type="DosageScheduleStatusChanged",
            aggregate_type="DOSAGE_SCHEDULE",
            aggregate_id=schedule.public_id,
            payload={
                "schedule_ref": schedule.public_id,
                "patient_medication_ref": med.public_id,
                "patient_user_ref": med.patient_user_ref,
                "from_status": from_status,
                "to_status": schedule.status,
                "actor": actor_of(principal),
            },
        )
    return schedule


# ----------------------------------------------------------------------------- الجدول المقترح [قرار المستخدم]


def _activate_proposal(
    session: Session, schedule: DosageSchedule, med: PatientMedication, now, *, replace_open: bool, principal: Principal | None
) -> None:
    """المريض يفعّل اقتراح الصيدلي: يبدأ اليوم وبالمدة نفسها."""
    if med.status != "ACTIVE":
        raise Conflict("This medication is stopped. Reactivate it first.", code="PATIENT_MEDICATION_STOPPED")
    opened = session.scalar(
        select(DosageSchedule)
        .where(DosageSchedule.patient_medication_id == med.id, DosageSchedule.status.in_(OPEN))
        .with_for_update()
    )
    if opened is not None:
        if not replace_open:
            raise Conflict(
                "This medication already has an open schedule. End it before creating a new one.",
                code="SCHEDULE_ALREADY_OPEN",
            )
        change(session, opened, med, status="ENDED", end_date=None, instructions=None, principal=principal)
    today = utc_to_local_date(now, schedule.timezone)
    length = (schedule.end_date - schedule.start_date) if schedule.end_date else None
    schedule.start_date = today
    schedule.end_date = today + length if length is not None else None
    schedule.active_since = now


def _plan_parts(plan: dict[str, Any]) -> tuple[list[int], list[tuple[time, Decimal]], int | None, str | None] | None:
    """خطة الصيدلي كما وصلت في الحدث، أو None إن لم تصلح (لا تجعل الحدث يُرفض)."""
    try:
        days = sorted({int(d) for d in plan["days_of_week"]})
        times = sorted({time.fromisoformat(t["time"]): Decimal(str(t["dose_amount"])) for t in plan["times"]}.items())
        duration = plan.get("duration_days")
        duration = int(duration) if duration is not None else None
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None
    if not days or not times or any(not 1 <= d <= 7 for d in days) or any(a <= 0 for _, a in times):
        return None
    if duration is not None and not 1 <= duration <= 365:
        return None
    instructions = plan.get("instructions")
    return days, times, duration, (str(instructions)[:500] if instructions else None)


def propose(
    session: Session,
    *,
    patient_user_ref: str,
    order_item_ref: str,
    pharmacy_name: str,
    plan: dict[str, Any],
    timezone: str,
    notify: bool,
    activate: bool = True,
) -> DosageSchedule | None:
    """جدول الصيدلي على الدواء الذي جاء من صنف الطلب هذا. اقتراح سابق لم يُفعَّل من الصنف نفسه يُستبدل.

    [قرار المستخدم] activate: يُفعَّل فورًا (ويُنهى جدول مفتوح سابق للدواء)، فيبدأ التذكير بلا خطوة من المريض.
    """
    parts = _plan_parts(plan)
    if parts is None:
        logger.warning("Ignoring an invalid dose plan for order item %s", order_item_ref)
        return None
    days, times, duration, instructions = parts
    acquisition = session.scalar(select(Acquisition).where(Acquisition.order_item_ref == order_item_ref))
    if acquisition is None:
        logger.warning("No medication record for order item %s; dose plan ignored", order_item_ref)
        return None
    med = session.scalar(
        select(PatientMedication).where(PatientMedication.id == acquisition.patient_medication_id).with_for_update()
    )
    if med is None or med.patient_user_ref != patient_user_ref:
        return None

    previous = list(
        session.scalars(
            select(DosageSchedule.id).where(
                DosageSchedule.source_order_item_ref == order_item_ref, DosageSchedule.status == "PROPOSED"
            )
        ).all()
    )
    if previous:
        session.execute(delete(ScheduleDay).where(ScheduleDay.schedule_id.in_(previous)))
        session.execute(delete(DoseTime).where(DoseTime.schedule_id.in_(previous)))
        session.execute(delete(DosageSchedule).where(DosageSchedule.id.in_(previous)))

    now = utc_now()
    today = utc_to_local_date(now, timezone)
    schedule = DosageSchedule(
        patient_medication_id=med.id,
        status="PROPOSED",
        start_date=today,
        end_date=today + timedelta(days=duration - 1) if duration else None,
        timezone=timezone,
        instructions=instructions,
        proposed_by=(pharmacy_name or "الصيدلية")[:150],
        source_order_item_ref=order_item_ref,
        active_since=now,
    )
    session.add(schedule)
    session.flush()
    session.add_all([ScheduleDay(schedule_id=schedule.id, day_of_week=d) for d in days])
    session.add_all([DoseTime(schedule_id=schedule.id, time_of_day=t, dose_amount=a) for t, a in times])
    session.flush()
    if activate:
        change(session, schedule, med, status="ACTIVE", end_date=None, instructions=None, principal=None, replace_open=True)
    if notify:
        record_event(
            session,
            OutboxEvent,
            event_type="DoseScheduleProposed",
            aggregate_type="DOSAGE_SCHEDULE",
            aggregate_id=schedule.public_id,
            payload={
                "schedule_ref": schedule.public_id,
                "patient_medication_ref": med.public_id,
                "patient_user_ref": med.patient_user_ref,
                "brand_name": med.brand_name,
                "strength": med.strength,
                "pharmacy_name": schedule.proposed_by,
            },
        )
    return schedule
