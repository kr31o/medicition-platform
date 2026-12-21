from flask import Flask

from medplat.security import public_key_available
from medplat.web import create_service_app


def create_app() -> Flask:
    from app import admin_pharmacies, internal_routes, patient_pharmacies, pharmacy_inventory, pharmacy_profile
    from app.models import database

    return create_service_app(
        service_name="pharmacy-service",
        blueprints=[
            pharmacy_profile.owner,
            patient_pharmacies.public,
            admin_pharmacies.admin,
            internal_routes.pharmacies_api,
            pharmacy_inventory.owner,
            internal_routes.orders_api,
            internal_routes.supplies_api,
        ],
        readiness={"database": database.ping, "jwt_public_key": public_key_available},
    )
