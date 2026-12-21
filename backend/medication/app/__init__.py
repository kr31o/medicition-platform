from flask import Flask

from medplat.web import create_service_app
from medplat.security import public_key_available


def create_app() -> Flask:
    from app.models import database
    from app.catalog_routes import public
    from app.admin_medications import admin
    from app.internal_medications import internal, stock_internal
    from app.request_routes import requests_admin, requests_public

    return create_service_app(
        service_name="medication-service",
        blueprints=[public, admin, internal, requests_public, requests_admin, stock_internal],
        readiness={"database": database.ping, "jwt_public_key": public_key_available},
    )
