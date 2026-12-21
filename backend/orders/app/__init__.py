from flask import Flask

from medplat.web import create_service_app
from medplat.security import public_key_available


def create_app() -> Flask:
    from app.models import database
    from app.patient_orders import patient
    from app.pharmacy_orders import pharmacy
    from app.internal_orders import internal
    from app.conversation_routes import messaging

    return create_service_app(
        service_name="orders-service",
        blueprints=[patient, pharmacy, internal, messaging],
        readiness={"database": database.ping, "jwt_public_key": public_key_available},
    )
