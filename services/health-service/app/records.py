"""سجل أدوية المريض: الإضافة من الصرف، والكمية، والتنبيه قبل النفاد."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import schedules
from app.config import settings
from app.models import Acquisition, DosageSchedule, OutboxEvent, PatientMedication
from medplat.web import NotFound
from medplat.events import EventEnvelope, record_event
from medplat.util import parse_iso_utc, plain_decimal
from medplat.security import actor_of


def view(med: PatientMedication, *, open_schedule: DosageSchedule | None = None, proposed: int = 0) -> dict[str, Any]:
    return {
        "id": med.public_id,
        "medication_id": med.medication_ref,
        "brand_name": med.brand_name,
        "generic_name": med.generic_name,
        "strength": med.strength,
        "dosage_form": med.dosage_form,
        "unit": med.unit,
        "quantity_on_hand": plain_decimal(med.quantity_on_hand),
        "min_quantity": plain_decimal(med.min_quantity),
        "is_running_low": med.min_quantity is not None and med.quantity_on_hand <= med.min_quantity,
        "status": med.status,
        "open_schedule_id": open_schedule.public_id if open_schedule else None,
        # [قرار المستخدم] جداول اقترحها الصيدلي ولم يفعّلها المريض بعد.
        "proposed_schedules": proposed,
        "created_at": med.created_at,
        "updated_at": med.updated_at,
    }


def acquisition_view(row: Acquisition) -> dict[str, Any]:
    return {
        "id": row.public_id,
        "order_id": row.order_ref,
        "pharmacy": {"id": row.pharmacy_ref, "name": row.pharmacy_name},
        "packs": row.packs,
        "pack_size": plain_decimal(row.pack_size),
        "units_added": plain_decimal(row.units_added),
        "acquired_at": row.acquired_at,
    }


def load(session: Session, patient_user_ref: str, public_id: str, *, lock: bool = False) -> PatientMedication:
    statement = select(PatientMedication).where(
        PatientMedication.patient_user_ref == patient_user_ref, PatientMedication.public_id == public_id
    )
    if lock:
        statement = statement.with_for_update()
    med = session.scalar(statement)
    if med is None:
        raise NotFound("Medication record not found.", code="PATIENT_MEDICATION_NOT_FOUND")
    return med


def open_schedules(session: Session, med_ids: list[int]) -> dict[int, DosageSchedule]:
    if not med_ids:
        return {}
    rows = session.scalars(
        select(DosageSchedule).where(
            DosageSchedule.patient_medication_id.in_(med_ids), DosageSchedule.status.in_(("ACTIVE", "PAUSED"))
        )
    ).all()
    return {row.patient_medication_id: row for row in rows}


def proposed_counts(session: Session, med_ids: list[int]) -> dict[int, int]:
    if not med_ids:
        return {}
    rows = session.execute(
        select(DosageSchedule.patient_medication_id, func.count())
        .where(DosageSchedule.patient_medication_id.in_(med_ids), DosageSchedule.status == "PROPOSED")
        .group_by(DosageSchedule.patient_medication_id)
    ).all()
    return {med_id: int(n) for med_id, n in rows}


def acquisitions(session: Session, med: PatientMedication) -> list[Acquisition]:
    return list(
        session.scalars(
            select(Acquisition).where(Acquisition.patient_medication_id == med.id).order_by(Acquisition.acquired_at.desc())
        ).all()
    )


def running_low_event(session: Session, med: PatientMedication, *, before: Decimal, after: Decimal) -> None:
    """عند عبور الحد الأدنى نزولًا فقط (FR-HLT-04)، مثل تنبيه المخزون المنخفض."""
    if med.min_quantity is None:
        return
    if before > med.min_quantity >= after:
        record_event(
            session,
            OutboxEvent,
            event_type="MedicationRunningLow",
            aggregate_type="PATIENT_MEDICATION",
            aggregate_id=med.public_id,
            payload={
                "patient_medication_ref": med.public_id,
                "patient_user_ref": med.patient_user_ref,
                "brand_name": med.brand_name,
                "strength": med.strength,
                "quantity_on_hand": plain_decimal(after),
                "min_quantity": plain_decimal(med.min_quantity),
                "unit": med.unit,
            },
        )


def consume_units(session: Session, med_id: int, amount: Decimal) -> tuple[Decimal, Decimal]:
    """ينقص الكمية بجرعة مأخوذة، ولا ينزل تحت الصفر.

    المريض قد يملك علبة من خارج المنصة، فالسجل تقديري لا مخزن حقيقي:
    لا نرفض تسجيل جرعة لأن الرصيد صفر، لكن لا نسمح بقيمة سالبة.
    """
    before = session.scalar(
        select(PatientMedication.quantity_on_hand).where(PatientMedication.id == med_id).with_for_update()
    )
    session.execute(
        update(PatientMedication)
        .where(PatientMedication.id == med_id)
        .values(quantity_on_hand=func.greatest(PatientMedication.quantity_on_hand - amount, 0))
        .execution_options(synchronize_session=False)
    )
    after = session.scalar(select(PatientMedication.quantity_on_hand).where(PatientMedication.id == med_id))
    return Decimal(before), Decimal(after)


# ----------------------------------------------------------------------------- الاستهلاك من order


def on_order_dispensed(session: Session, envelope: EventEnvelope) -> None:
    """UC-HLT-01: الصرف يُنشئ أو يزيد سجل الدواء ويضيف عملية حصول.

    يعمل داخل نفس transaction صف الـ inbox، فالحدث المكرر لا يزيد
    الكمية مرتين (BR-023). وعنصر الطلب له قيد فريد في acquisitions
    كخط دفاع ثانٍ لو وصل نفس الصرف بمعرّف حدث مختلف.
    """
    payload = envelope.payload
    patient = payload["patient_user_ref"]
    acquired_at = parse_iso_utc(payload["dispensed_at"])

    for item in payload["items"]:
        existing = session.scalar(select(Acquisition.id).where(Acquisition.order_item_ref == item["order_item_ref"]))
        if existing:
            continue
        packs = int(item["quantity"])
        pack_size = Decimal(str(item["pack_size"]))
        units = pack_size * packs

        med = session.scalar(
            select(PatientMedication)
            .where(PatientMedication.patient_user_ref == patient, PatientMedication.medication_ref == item["medication_ref"])
            .with_for_update()
        )
        created = med is None
        if created:
            med = PatientMedication(
                patient_user_ref=patient,
                medication_ref=item["medication_ref"],
                brand_name=item["brand_name"],
                generic_name=item["generic_name"],
                strength=item["strength"],
                dosage_form=item["dosage_form"],
                unit=item["pack_unit"],
                quantity_on_hand=units,
                status="ACTIVE",
            )
            session.add(med)
        else:
            med.quantity_on_hand = med.quantity_on_hand + units
            med.status = "ACTIVE"
        session.flush()
        session.add(
            Acquisition(
                patient_medication_id=med.id,
                order_ref=payload["order_ref"],
                order_item_ref=item["order_item_ref"],
                pharmacy_ref=payload["pharmacy_ref"],
                pharmacy_name=payload["pharmacy_name"],
                packs=packs,
                pack_size=pack_size,
                units_added=units,
                acquired_at=acquired_at,
            )
        )
        if item.get("dose_plan"):
            # [قرار المستخدم] مواعيد الصيدلي تصل مع الدواء نفسه وتعمل فورًا؛ إشعار الصرف يكفي، فلا إشعار ثانٍ.
            session.flush()
            schedules.propose(
                session,
                patient_user_ref=patient,
                order_item_ref=item["order_item_ref"],
                pharmacy_name=payload["pharmacy_name"],
                plan=item["dose_plan"],
                timezone=settings().default_timezone,
                notify=False,
            )
        record_event(
            session,
            OutboxEvent,
            event_type="PatientMedicationAdded" if created else "PatientMedicationReplenished",
            aggregate_type="PATIENT_MEDICATION",
            aggregate_id=med.public_id,
            payload={
                "patient_medication_ref": med.public_id,
                "patient_user_ref": patient,
                "medication_ref": med.medication_ref,
                "order_ref": payload["order_ref"],
                "order_item_ref": item["order_item_ref"],
                "units_added": plain_decimal(units),
                "actor": actor_of(None),
            },
            causation_id=envelope.event_id,
            correlation_id=envelope.correlation_id,
        )


def on_item_dose_planned(session: Session, envelope: EventEnvelope) -> None:
    """[قرار المستخدم] الصيدلي كتب المواعيد بعد الصرف: جدول فعّال جديد بدل السابق، وإشعار للمريض."""
    payload = envelope.payload
    schedules.propose(
        session,
        patient_user_ref=payload["patient_user_ref"],
        order_item_ref=payload["order_item_ref"],
        pharmacy_name=payload.get("pharmacy_name") or "",
        plan=payload["dose_plan"],
        timezone=settings().default_timezone,
        notify=True,
    )
