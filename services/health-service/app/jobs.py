"""المهام الدورية لـ health-service (عامل الخلفية).

1. **DoseDue**: تذكير لكل جرعة حان وقتها (FR-NOT-04).
2. **MISSED**: جرعة مرّ عليها وقت السماح بلا تسجيل تُعلَّم فائتة (FR-HLT-12).

كل حدث هنا له معرّف **حتمي** (uuid5 من الجرعة)، والـ outbox عليه
قيد فريد على event_id. فتشغيل المهمة مرتين، أو عاملان معًا بالخطأ، لا
يرسل تذكيرين لنفس الجرعة أبدًا.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import database, DosageSchedule, DoseLog, OutboxEvent, PatientMedication
from app.schedules import days_of, shape_of, times_of
from app.timeline import occurrences
from medplat.events import record_event, stable_event_id
from medplat.util import plain_decimal, utc_now

logger = logging.getLogger(__name__)


def _active(session: Session):
    rows = session.execute(
        select(DosageSchedule, PatientMedication)
        .join(PatientMedication, PatientMedication.id == DosageSchedule.patient_medication_id)
        .where(DosageSchedule.status == "ACTIVE", PatientMedication.status == "ACTIVE")
    ).all()
    ids = [s.id for s, _ in rows]
    return rows, days_of(session, ids), times_of(session, ids)


def _existing_event_ids(session: Session, ids: list[str]) -> set[str]:
    if not ids:
        return set()
    return set(session.scalars(select(OutboxEvent.event_id).where(OutboxEvent.event_id.in_(ids))).all())


def emit_due_reminders(now: datetime | None = None) -> int:
    now = now or utc_now()
    start = now - timedelta(minutes=settings().due_lookback_minutes)
    emitted = 0
    with database.transaction() as session:
        rows, days, times = _active(session)
        candidates = []
        for schedule, med in rows:
            by_id = {t.id: t for t in times[schedule.id]}
            for occ in occurrences(shape_of(schedule, days[schedule.id]), [(t.id, t.time_of_day) for t in by_id.values()], start, now + timedelta(seconds=1)):
                if occ.scheduled_at < schedule.active_since:
                    continue
                candidates.append((stable_event_id("DoseDue", occ.dose_time_id, occ.scheduled_date), occ, by_id[occ.dose_time_id], schedule, med))
        already = _existing_event_ids(session, [c[0] for c in candidates])
        logged = set()
        if candidates:
            logged = {
                (log.dose_time_id, log.scheduled_date)
                for log in session.scalars(
                    select(DoseLog).where(DoseLog.dose_time_id.in_({c[1].dose_time_id for c in candidates}))
                    .where(DoseLog.scheduled_at >= start)
                ).all()
            }
        for event_id, occ, dose_time, schedule, med in candidates:
            if event_id in already or (occ.dose_time_id, occ.scheduled_date) in logged:
                continue
            record_event(
                session,
                OutboxEvent,
                event_id=event_id,
                event_type="DoseDue",
                aggregate_type="DOSE_TIME",
                aggregate_id=dose_time.public_id,
                payload={
                    "patient_user_ref": med.patient_user_ref,
                    "patient_medication_ref": med.public_id,
                    "dose_time_ref": dose_time.public_id,
                    "brand_name": med.brand_name,
                    "strength": med.strength,
                    "dose_amount": plain_decimal(dose_time.dose_amount),
                    "unit": med.unit,
                    "scheduled_date": occ.scheduled_date,
                    "scheduled_at": occ.scheduled_at,
                    "local_time": dose_time.time_of_day,
                    "timezone": schedule.timezone,
                    "instructions": schedule.instructions,
                },
                occurred_at=occ.scheduled_at,
            )
            emitted += 1
    return emitted


def mark_missed(now: datetime | None = None) -> int:
    config = settings()
    now = now or utc_now()
    start = now - timedelta(hours=config.missed_lookback_hours)
    end = now - timedelta(minutes=config.missed_grace_minutes)
    marked = 0
    with database.transaction() as session:
        rows, days, times = _active(session)
        pending = []
        for schedule, med in rows:
            by_id = {t.id: t for t in times[schedule.id]}
            for occ in occurrences(shape_of(schedule, days[schedule.id]), [(t.id, t.time_of_day) for t in by_id.values()], start, end):
                if occ.scheduled_at >= schedule.active_since:
                    pending.append((occ, by_id[occ.dose_time_id], med))
        if not pending:
            return 0
        logged = {
            (log.dose_time_id, log.scheduled_date)
            for log in session.scalars(
                select(DoseLog).where(DoseLog.dose_time_id.in_({o.dose_time_id for o, _, _ in pending}), DoseLog.scheduled_at >= start)
            ).all()
        }
        for occ, dose_time, med in pending:
            if (occ.dose_time_id, occ.scheduled_date) in logged:
                continue
            try:
                # savepoint لكل جرعة: إن سجّلها المريض في نفس اللحظة يفوز
                # تسجيله ويُتخطى هذا الصف وحده دون إلغاء البقية.
                with session.begin_nested():
                    session.add(
                        DoseLog(
                            dose_time_id=dose_time.id,
                            patient_user_ref=med.patient_user_ref,
                            scheduled_date=occ.scheduled_date,
                            scheduled_at=occ.scheduled_at,
                            status="MISSED",
                            source="SYSTEM",
                            dose_amount=dose_time.dose_amount,
                            taken_at=None,
                            recorded_at=now,
                        )
                    )
                marked += 1
            except IntegrityError:
                continue
    return marked


def run_all() -> None:
    reminders = emit_due_reminders()
    missed = mark_missed()
    if reminders or missed:
        logger.info("Health jobs: %s reminder(s), %s missed", reminders, missed)
