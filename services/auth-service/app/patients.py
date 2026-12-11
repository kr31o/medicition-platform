"""ملف المريض: الاسم والميلاد والجنس (FR-PAT-01..04).

    POST  /api/v1/patients/me                      إنشاء الملف       FR-PAT-01
    GET   /api/v1/patients/me                      قراءة الملف       FR-PAT-02
    PATCH /api/v1/patients/me                      تعديل الملف       FR-PAT-03
    GET   /internal/v1/patients/by-user/<user_ref> للخدمات الأخرى (order، medication)

كان خدمة مستقلة (patient-service) ثم دُمج هنا [قرار المستخدم]: الملف يتبع الحساب
واحدًا لواحد، فمكانه قاعدة الحسابات نفسها. المسارات بقيت كما هي.

لا يوجد مسار يأخذ معرّف مريض من العميل: الملف دائمًا "ملفي" المستخرج من
الـ token. هكذا يستحيل بناءً — لا بالفحص — أن يصل مريض إلى ملف غيره
(FR-PAT-04).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from flask import Blueprint
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import transaction
from app.models import GENDERS, OutboxEvent, Patient
from medplat.db import is_duplicate_key
from medplat.events import record_event
from medplat.internal import require_internal
from medplat.security import Principal, actor_of, current_principal, require_auth
from medplat.util import utc_now
from medplat.validation import Fields, json_body
from medplat.web import Conflict, created, NotFound, ok, ValidationFailed

public = Blueprint("patients", __name__, url_prefix="/api/v1/patients")
internal = Blueprint("patients_internal", __name__, url_prefix="/internal/v1/patients")

FIELDS = ("full_name", "date_of_birth", "gender")
CLEARABLE = ("date_of_birth", "gender")


def _view(patient: Patient) -> dict[str, Any]:
    return {
        "id": patient.public_id,
        "user_ref": patient.user_ref,
        "full_name": patient.full_name,
        "date_of_birth": patient.date_of_birth,
        "gender": patient.gender,
        "created_at": patient.created_at,
        "updated_at": patient.updated_at,
    }


def _read(fields: Fields, *, required: bool) -> dict[str, Any]:
    values = {
        "full_name": fields.string("full_name", required=required, min_len=2, max_len=120),
        "date_of_birth": fields.date("date_of_birth", required=False),
        "gender": fields.choice("gender", GENDERS, required=False),
    }
    birth: date | None = values["date_of_birth"]
    if birth is not None and not date(1900, 1, 1) <= birth <= utc_now().date():
        fields.errors["date_of_birth"] = "Date of birth must be between 1900-01-01 and today."
    return values


def _load(session, principal: Principal, *, lock: bool = False) -> Patient:
    statement = select(Patient).where(Patient.user_ref == principal.user_ref)
    if lock:
        statement = statement.with_for_update()
    patient = session.scalar(statement)
    if patient is None:
        raise NotFound("Patient profile has not been created yet.", code="PATIENT_PROFILE_NOT_FOUND")
    return patient


@public.post("/me")
@require_auth("PATIENT")
def create_profile():
    principal = current_principal()
    fields = Fields(json_body(), allowed=FIELDS)
    values = _read(fields, required=True)
    fields.raise_if_invalid()

    patient = Patient(user_ref=principal.user_ref, **values)
    try:
        with transaction() as session:
            session.add(patient)
            session.flush()
            record_event(
                session,
                OutboxEvent,
                event_type="PatientProfileCreated",
                aggregate_type="PATIENT",
                aggregate_id=patient.public_id,
                payload={
                    "patient_ref": patient.public_id,
                    "user_ref": principal.user_ref,
                    "actor": actor_of(principal),
                },
            )
    except IntegrityError as exc:
        if is_duplicate_key(exc, "uq_patients_user_ref"):
            raise Conflict("A patient profile already exists for this account.", code="PATIENT_PROFILE_EXISTS") from exc
        raise

    with transaction() as session:
        return created(_view(_load(session, principal)))


@public.get("/me")
@require_auth("PATIENT")
def get_profile():
    with transaction() as session:
        return ok(_view(_load(session, current_principal())))


@public.patch("/me")
@require_auth("PATIENT")
def update_profile():
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=FIELDS)
    values = _read(fields, required=False)
    fields.raise_if_invalid()
    changes = {key: value for key, value in values.items() if key in body and value is not None}
    # null صريح يمسح الحقل الاختياري (PATCH): كانت الواجهة تقول "حُفظ" ثم تعود القيمة القديمة.
    for key in CLEARABLE:
        if key in body and body[key] is None:
            changes[key] = None
    if not changes:
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})

    with transaction() as session:
        patient = _load(session, principal, lock=True)
        changed = [key for key, value in changes.items() if getattr(patient, key) != value]
        for key in changed:
            setattr(patient, key, changes[key])
        if changed:
            session.flush()
            # أسماء الحقول فقط لا قيمها: الحدث يعلن أن الملف تغيّر، ولا يحمل
            # نسخة من البيانات الشخصية.
            record_event(
                session,
                OutboxEvent,
                event_type="PatientProfileUpdated",
                aggregate_type="PATIENT",
                aggregate_id=patient.public_id,
                payload={
                    "patient_ref": patient.public_id,
                    "user_ref": principal.user_ref,
                    "changed_fields": changed,
                    "actor": actor_of(principal),
                },
            )

    with transaction() as session:
        return ok(_view(_load(session, principal)))


@internal.get("/by-user/<uuid:user_ref>")
@require_internal
def by_user(user_ref):
    with transaction() as session:
        patient = session.scalar(select(Patient).where(Patient.user_ref == str(user_ref)))
    if patient is None:
        raise NotFound("Patient profile not found.", code="PATIENT_PROFILE_NOT_FOUND")
    return ok({"id": patient.public_id, "user_ref": patient.user_ref, "full_name": patient.full_name})
