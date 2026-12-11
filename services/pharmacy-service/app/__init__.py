from flask import Flask

from medplat.web import create_service_app
from medplat.security import public_key_available


def create_app() -> Flask:
    from app.models import database
    from app import inventory
    from app.routes import admin, internal, owner, public

    return create_service_app(
        service_name="pharmacy-service",
        blueprints=[owner, public, admin, internal, inventory.owner, inventory.internal, inventory.supplies_internal],
        readiness={"database": database.ping, "jwt_public_key": public_key_available},
    )
