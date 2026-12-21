from flask import Flask

from medplat.events import EventConsumer
from medplat.web import create_service_app
from medplat.security import public_key_available


def create_app() -> Flask:
    from app.notification_handlers import HANDLERS
    from app.models import database, INBOX_CONSTRAINT, InboxEvent
    from app.notification_routes import notifications

    events = EventConsumer(
        database=database,
        inbox_model=InboxEvent,
        inbox_constraint=INBOX_CONSTRAINT,
        service="notification",
        handlers=HANDLERS,
    )
    return create_service_app(
        service_name="notification-service",
        blueprints=[notifications, events.blueprint()],
        readiness={"database": database.ping, "jwt_public_key": public_key_available},
    )
