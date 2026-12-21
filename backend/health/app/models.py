from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    Index,
    SmallInteger,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, DECIMAL, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from medplat.config import database_settings
from medplat.db import (
    Database,
    allowed_values_sql,
    created_at_column,
    id_column,
    public_id_column,
    ref_column,
    updated_at_column,
)
from medplat.events import define_inbox_model, define_outbox_model


class Base(DeclarativeBase):
    pass


database = Database(database_settings("HEALTH"))
OutboxEvent = define_outbox_model(Base, "health")
InboxEvent = define_inbox_model(Base, "health")
INBOX_CONSTRAINT = "uq_health_inbox_event_id"


MEDICATION_STATUSES = ("ACTIVE", "STOPPED")
SCHEDULE_STATUSES = ("PROPOSED", "ACTIVE", "PAUSED", "ENDED", "DISMISSED")
DOSE_STATUSES = ("TAKEN", "MISSED", "SKIPPED")


def _fk(target: str, name: str):
    return mapped_column(
        BIGINT(unsigned=True), ForeignKey(target, name=name, ondelete="RESTRICT"), nullable=False
    )


class PatientMedication(Base):
    __tablename__ = "patient_medications"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    patient_user_ref: Mapped[str] = ref_column("patient_user_public_id", key="patient_user_ref")
    medication_ref: Mapped[str] = ref_column("medication_public_id", key="medication_ref")
    brand_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    generic_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    strength: Mapped[str] = mapped_column(VARCHAR(50), nullable=False)
    dosage_form: Mapped[str] = mapped_column(VARCHAR(24), nullable=False)
    unit: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    quantity_on_hand: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    min_quantity: Mapped[Decimal | None] = mapped_column(DECIMAL(12, 2), nullable=True)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_patient_medications_public_id"),
        UniqueConstraint("patient_user_ref", "medication_ref", name="uq_patient_medications_patient_medication"),
        CheckConstraint("quantity_on_hand >= 0", name="chk_patient_medications_quantity"),
        CheckConstraint("min_quantity IS NULL OR min_quantity >= 0", name="chk_patient_medications_min_quantity"),
        CheckConstraint(allowed_values_sql("status", MEDICATION_STATUSES), name="chk_patient_medications_status"),
    )


class Acquisition(Base):

    __tablename__ = "patient_medication_acquisitions"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    patient_medication_id: Mapped[int] = _fk("patient_medications.id", "fk_acquisitions_patient_medication")
    order_ref: Mapped[str] = ref_column("order_public_id", key="order_ref")
    order_item_ref: Mapped[str] = ref_column("order_item_public_id", key="order_item_ref")
    pharmacy_ref: Mapped[str] = ref_column("pharmacy_public_id", key="pharmacy_ref")
    pharmacy_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    packs: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    pack_size: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    units_added: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_acquisitions_public_id"),

        UniqueConstraint("order_item_ref", name="uq_acquisitions_order_item"),
        Index("idx_acquisitions_patient_medication", "patient_medication_id", "acquired_at"),
        CheckConstraint("packs > 0", name="chk_acquisitions_packs"),
        CheckConstraint("units_added > 0", name="chk_acquisitions_units"),
    )


class DosageSchedule(Base):
    __tablename__ = "dosage_schedules"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    patient_medication_id: Mapped[int] = _fk("patient_medications.id", "fk_dosage_schedules_patient_medication")
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    timezone: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    instructions: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    proposed_by: Mapped[str | None] = mapped_column(VARCHAR(150), nullable=True)
    source_order_item_ref: Mapped[str | None] = ref_column("source_order_item_public_id", key="source_order_item_ref", nullable=True)
    active_since: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    open_slot: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        Computed("(CASE WHEN status IN ('ACTIVE', 'PAUSED') THEN patient_medication_id ELSE NULL END)", persisted=True),
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_dosage_schedules_public_id"),
        UniqueConstraint("open_slot", name="uq_dosage_schedules_open_slot"),
        Index("idx_dosage_schedules_medication", "patient_medication_id", "id"),
        Index("idx_dosage_schedules_status", "status"),
        Index("idx_dosage_schedules_source_item", "source_order_item_ref"),
        CheckConstraint(
            allowed_values_sql("status", SCHEDULE_STATUSES), name="chk_dosage_schedules_status"
        ),
        CheckConstraint(
            "status NOT IN ('PROPOSED', 'DISMISSED') OR proposed_by IS NOT NULL", name="chk_dosage_schedules_proposal"
        ),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="chk_dosage_schedules_dates"),
        CheckConstraint("status <> 'ENDED' OR end_date IS NOT NULL", name="chk_dosage_schedules_ended"),
    )


class ScheduleDay(Base):
    __tablename__ = "dose_schedule_days"

    id: Mapped[int] = id_column()
    schedule_id: Mapped[int] = _fk("dosage_schedules.id", "fk_dose_schedule_days_schedule")
    day_of_week: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint("schedule_id", "day_of_week", name="uq_dose_schedule_days_day"),
        CheckConstraint("day_of_week BETWEEN 1 AND 7", name="chk_dose_schedule_days_day"),
    )


class DoseTime(Base):
    __tablename__ = "dose_times"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    schedule_id: Mapped[int] = _fk("dosage_schedules.id", "fk_dose_times_schedule")
    time_of_day: Mapped[time] = mapped_column(Time, nullable=False)
    dose_amount: Mapped[Decimal] = mapped_column(DECIMAL(8, 2), nullable=False)

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_dose_times_public_id"),
        UniqueConstraint("schedule_id", "time_of_day", name="uq_dose_times_schedule_time"),
        CheckConstraint("dose_amount > 0", name="chk_dose_times_amount"),
    )


class DoseLog(Base):
    __tablename__ = "dose_logs"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    dose_time_id: Mapped[int] = _fk("dose_times.id", "fk_dose_logs_dose_time")
    patient_user_ref: Mapped[str] = ref_column("patient_user_public_id", key="patient_user_ref")
    scheduled_date: Mapped[date] = mapped_column(Date, nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    source: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    dose_amount: Mapped[Decimal] = mapped_column(DECIMAL(8, 2), nullable=False)
    taken_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    note: Mapped[str | None] = mapped_column(VARCHAR(255), nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_dose_logs_public_id"),

        UniqueConstraint("dose_time_id", "scheduled_date", name="uq_dose_logs_identity"),
        Index("idx_dose_logs_patient_scheduled", "patient_user_ref", "scheduled_at"),
        CheckConstraint(allowed_values_sql("status", DOSE_STATUSES), name="chk_dose_logs_status"),
        CheckConstraint("source IN ('PATIENT', 'SYSTEM')", name="chk_dose_logs_source"),
        CheckConstraint("(status = 'TAKEN') = (taken_at IS NOT NULL)", name="chk_dose_logs_taken_at"),
        CheckConstraint("status <> 'MISSED' OR source = 'SYSTEM'", name="chk_dose_logs_missed_source"),
    )
