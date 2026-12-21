from decimal import Decimal

from flask import Blueprint, request
from sqlalchemy import select

from app import records, schedules
from app.models import database, PatientMedication
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body
from medplat.web import ok, ValidationFailed

health = Blueprint("health", __name__, url_prefix="/api/v1/health")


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
        ids = [med.id for med in meds]
        opened = records.open_schedules(session, ids)
        proposed = records.proposed_counts(session, ids)
        return ok([
            records.format_patient_medication(med, open_schedule=opened.get(med.id), proposed=proposed.get(med.id, 0))
            for med in meds
        ])


@health.get("/medications/<uuid:med_id>")
@require_auth("PATIENT")
def get_medication(med_id):
    principal = current_principal()
    with database.transaction() as session:
        med = records.get_patient_medication(session, principal.user_ref, str(med_id))
        opened = records.open_schedules(session, [med.id])
        proposed = records.proposed_counts(session, [med.id])
        return ok(
            {
                **records.format_patient_medication(med, open_schedule=opened.get(med.id), proposed=proposed.get(med.id, 0)),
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
        med = records.get_patient_medication(session, principal.user_ref, str(med_id), lock=True)
        if "min_quantity" in body:
            med.min_quantity = min_quantity
        if status and status != med.status:
            med.status = status
            if status == "STOPPED":
                opened = records.open_schedules(session, [med.id]).get(med.id)
                if opened is not None:
                    schedules.change_schedule(session, opened, med, status="ENDED", end_date=None, instructions=None, principal=principal)
        session.flush()
        session.refresh(med)
        opened = records.open_schedules(session, [med.id])
        return ok(records.format_patient_medication(med, open_schedule=opened.get(med.id)))
