"""الجرعات: عرض اليوم، التسجيل، والسجل (FR-HLT-09..13، UC-HLT-03)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import records
from app.config import settings
from app.models import DosageSchedule, DoseLog, DoseTime, OutboxEvent, PatientMedication
from app.schedules import days_of, shape_of, times_of
from app.timeline import is_scheduled_day, local_to_utc
from medplat.web import ApiError, Conflict, NotFound
from medplat.util import plain_decimal, utc_now
from medplat.events import record_event
from medplat.security import Principal, actor_of


class DoseOutOfWindow(ApiError):
    status, code = 422, "DOSE_OUT_OF_WINDOW"


def _state(log: DoseLog | None, scheduled_at: datetime, now: datetime) -> str:
    if log is not None:
        return log.status
    config = settings()
    if now < scheduled_at - timedelta(minutes=config.early_window_minutes):
        return "UPCOMING"
    if now <= scheduled_at + timedelta(minutes=config.missed_grace_minutes):
        return "DUE"
    return "OVERDUE"


def day_view(session: Session, patient_user_ref: str, day: date) -> list[dict[str, Any]]:
    """جرعات يوم محدد لكل الجداول النشطة، مع حالة كل جرعة."""
    rows = session.execute(
        select(DosageSchedule, PatientMedication)
        .join(PatientMedication, PatientMedication.id == DosageSchedule.patient_medication_id)
        .where(PatientMedication.patient_user_ref == patient_user_ref, DosageSchedule.status == "ACTIVE")
    ).all()
    ids = [s.id for s, _ in rows]
    days, times = days_of(session, ids), times_of(session, ids)
    all_time_ids = [t.id for ts in times.values() for t in ts]
    logs = {}
    if all_time_ids:
        logs = {
            log.dose_time_id: log
            for log in session.scalars(
                select(DoseLog).where(DoseLog.dose_time_id.in_(all_time_ids), DoseLog.scheduled_date == day)
            ).all()
        }
    now = utc_now()
    result = []
    for schedule, med in rows:
        if not is_scheduled_day(shape_of(schedule, days[schedule.id]), day):
            continue
        for dose_time in times[schedule.id]:
            scheduled_at = local_to_utc(day, dose_time.time_of_day, schedule.timezone)
            log = logs.get(dose_time.id)
            # جرعة موعدها قبل إنشاء الجدول ليست "متأخرة": لم يكن هناك جدول
            # بعد. تظهر فقط إن سجّلها المريض فعلًا.
            if log is None and scheduled_at < schedule.created_at:
                continue
            result.append(
                {
                    "dose_time_id": dose_time.public_id,
                    "scheduled_date": day,
                    "local_time": dose_time.time_of_day,
                    "scheduled_at": scheduled_at,
                    "timezone": schedule.timezone,
                    "state": _state(log, scheduled_at, now),
                    "dose_amount": plain_decimal(dose_time.dose_amount),
                    "unit": med.unit,
                    "medication": {
                        "id": med.public_id,
                        "brand_name": med.brand_name,
                        "strength": med.strength,
                        "dosage_form": med.dosage_form,
                    },
                    "instructions": schedule.instructions,
                    "log": log_view(log) if log else None,
                }
            )
    return sorted(result, key=lambda r: r["scheduled_at"])


def log_view(log: DoseLog) -> dict[str, Any]:
    return {
        "id": log.public_id,
        "status": log.status,
        "source": log.source,
        "taken_at": log.taken_at,
        "recorded_at": log.recorded_at,
        "note": log.note,
    }


def _load_dose_time(session: Session, patient_user_ref: str, public_id: str):
    row = session.execute(
        select(DoseTime, DosageSchedule, PatientMedication)
        .join(DosageSchedule, DosageSchedule.id == DoseTime.schedule_id)
        .join(PatientMedication, PatientMedication.id == DosageSchedule.patient_medication_id)
        .where(DoseTime.public_id == public_id, PatientMedication.patient_user_ref == patient_user_ref)
    ).first()
    if row is None:
        raise NotFound("Dose time not found.", code="DOSE_TIME_NOT_FOUND")
    return row


def record(
    session: Session,
    *,
    principal: Principal,
    dose_time_public_id: str,
    scheduled_date: date,
    status: str,
    taken_at: datetime | None,
    note: str | None,
) -> DoseLog:
    """يسجل جرعة TAKEN أو SKIPPED. جرعة علّمها النظام MISSED يمكن تصحيحها ضمن نافذة التأخير."""
    config = settings()
    dose_time, schedule, med = _load_dose_time(session, principal.user_ref, dose_time_public_id)
    days = days_of(session, [schedule.id])[schedule.id]
    if not is_scheduled_day(shape_of(schedule, days), scheduled_date):
        raise ApiError(
            "No dose is scheduled at this time on this date.",
            code="NOT_A_SCHEDULED_DOSE",
            status=422,
        )
    scheduled_at = local_to_utc(scheduled_date, dose_time.time_of_day, schedule.timezone)
    now = utc_now()
    if now < scheduled_at - timedelta(minutes=config.early_window_minutes):
        raise DoseOutOfWindow("It is too early to record this dose.", details={"scheduled_at": scheduled_at})
    if now > scheduled_at + timedelta(hours=config.late_taken_window_hours):
        raise DoseOutOfWindow("This dose is too old to be recorded.", details={"scheduled_at": scheduled_at})
    if status == "TAKEN":
        taken_at = taken_at or now
        if taken_at > now + timedelta(minutes=1) or taken_at < scheduled_at - timedelta(minutes=config.early_window_minutes):
            raise ApiError(
                "Request validation failed.",
                code="VALIDATION_ERROR",
                status=422,
                details={"taken_at": "Must be between the allowed early time and now."},
            )
    else:
        taken_at = None

    # بلا FOR UPDATE عمدًا: قفل صف غير موجود في InnoDB يأخذ gap lock،
    # وتسجيلان متزامنان يتبادلانه فيقع deadlock. القيد الفريد والـ UPDATE
    # المشروط يكفيان لمنع التكرار دون أقفال.
    existing = session.scalar(
        select(DoseLog).where(DoseLog.dose_time_id == dose_time.id, DoseLog.scheduled_date == scheduled_date)
    )
    if existing is None and (schedule.status != "ACTIVE" or scheduled_at < schedule.active_since):
        # جرعة جديدة فقط ضمن فترة نشاط الجدول الحالية. بدون هذا كانت جرعة 8:00
        # تُسجَّل مرتين بعد "إنهاء الجدول وإنشاء جديد" في نفس اليوم (مرة لكل
        # جدول) فتُخصم الكمية مرتين، وتُسجَّل جرعات لجدول موقوف أو منتهٍ.
        # تصحيح جرعة فائتة موجودة مسموح دائمًا ضمن نافذة التأخير.
        raise Conflict(
            "This dose is outside the schedule's active period.",
            code="DOSE_NOT_IN_ACTIVE_PERIOD",
            details={"schedule_status": schedule.status},
        )
    if existing is not None:
        if existing.status != "MISSED":
            raise Conflict("This dose was already recorded.", code="DOSE_ALREADY_RECORDED")
        corrected = session.execute(
            update(DoseLog)
            .where(DoseLog.id == existing.id, DoseLog.status == "MISSED")
            .values(status=status, source="PATIENT", taken_at=taken_at, recorded_at=now, note=note)
            .execution_options(synchronize_session=False)
        )
        if corrected.rowcount != 1:
            raise Conflict("This dose was already recorded.", code="DOSE_ALREADY_RECORDED")
        session.refresh(existing)
        log = existing
        was_missed = True
    else:
        log = DoseLog(
            dose_time_id=dose_time.id,
            patient_user_ref=principal.user_ref,
            scheduled_date=scheduled_date,
            scheduled_at=scheduled_at,
            status=status,
            source="PATIENT",
            dose_amount=dose_time.dose_amount,
            taken_at=taken_at,
            recorded_at=now,
            note=note,
        )
        session.add(log)
        session.flush()  # UNIQUE(dose_time_id, scheduled_date) يرفض التسجيل المزدوج المتزامن
        was_missed = False

    if status == "TAKEN":
        before, after = records.consume_units(session, med.id, Decimal(dose_time.dose_amount))
        session.refresh(med)
        records.running_low_event(session, med, before=before, after=after)

    record_event(
        session,
        OutboxEvent,
        event_type="DoseRecorded",
        aggregate_type="DOSE_LOG",
        aggregate_id=log.public_id,
        payload={
            "dose_log_ref": log.public_id,
            "patient_user_ref": principal.user_ref,
            "status": status,
            "scheduled_at": scheduled_at,
            "corrected_from_missed": was_missed,
            "actor": actor_of(principal),
        },
    )
    return log


def history(session: Session, patient_user_ref: str, start: datetime, end: datetime, *, limit: int, offset: int):
    base = (
        select(DoseLog, DoseTime, PatientMedication)
        .join(DoseTime, DoseTime.id == DoseLog.dose_time_id)
        .join(DosageSchedule, DosageSchedule.id == DoseTime.schedule_id)
        .join(PatientMedication, PatientMedication.id == DosageSchedule.patient_medication_id)
        .where(DoseLog.patient_user_ref == patient_user_ref, DoseLog.scheduled_at >= start, DoseLog.scheduled_at < end)
    )
    total = session.scalar(
        select(func.count()).select_from(DoseLog).where(
            DoseLog.patient_user_ref == patient_user_ref, DoseLog.scheduled_at >= start, DoseLog.scheduled_at < end
        )
    )
    rows = session.execute(base.order_by(DoseLog.scheduled_at.desc(), DoseLog.id.desc()).limit(limit).offset(offset)).all()
    items = [
        {
            **log_view(log),
            "scheduled_date": log.scheduled_date,
            "scheduled_at": log.scheduled_at,
            "dose_amount": plain_decimal(log.dose_amount),
            "unit": med.unit,
            "medication": {"id": med.public_id, "brand_name": med.brand_name, "strength": med.strength},
        }
        for log, _, med in rows
    ]
    return items, int(total or 0)
