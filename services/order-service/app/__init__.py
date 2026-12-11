from flask import Flask

from medplat.web import create_service_app
from medplat.security import public_key_available


def create_app() -> Flask:
    from app.models import database
    from app.routes import internal, messaging, patient, pharmacy

    return create_service_app(
        service_name="order-service",
        blueprints=[patient, pharmacy, internal, messaging],
        readiness={"database": database.ping, "jwt_public_key": public_key_available},
    )
