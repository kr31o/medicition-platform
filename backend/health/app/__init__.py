from flask import Flask

from medplat.events import EventConsumer
from medplat.web import create_service_app
from medplat.security import public_key_available


def create_app() -> Flask:
    from app import records
    from app.models import database, INBOX_CONSTRAINT, InboxEvent
    from app.patient_medications import health
    from app.patient_schedules import schedule_routes
    from app.patient_doses import dose_routes

    events = EventConsumer(
        database=database,
        inbox_model=InboxEvent,
        inbox_constraint=INBOX_CONSTRAINT,
        service="health",
        handlers={
            "orders.OrderDispensed": records.on_order_dispensed,
            "orders.OrderItemDosePlanned": records.on_item_dose_planned,
        },
    )
    return create_service_app(
        service_name="health-service",
        blueprints=[health, schedule_routes, dose_routes, events.blueprint()],
        readiness={"database": database.ping, "jwt_public_key": public_key_available},
    )
