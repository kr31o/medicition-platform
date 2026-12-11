from flask import Flask

from medplat.events import EventConsumer
from medplat.web import create_service_app
from medplat.security import public_key_available


def create_app() -> Flask:
    from app import records
    from app.models import database, INBOX_CONSTRAINT, InboxEvent
    from app.routes import health

    # الأحداث التي تهم health تصلها على POST /internal/v1/events من عامل order.
    events = EventConsumer(
        database=database,
        inbox_model=InboxEvent,
        inbox_constraint=INBOX_CONSTRAINT,
        service="health",
        handlers={
            "order.OrderDispensed": records.on_order_dispensed,
            "order.OrderItemDosePlanned": records.on_item_dose_planned,
        },
    )
    return create_service_app(
        service_name="health-service",
        blueprints=[health, events.blueprint()],
        readiness={"database": database.ping, "jwt_public_key": public_key_available},
    )
