from __future__ import annotations

from uuid import UUID, uuid4

from flask import Flask, g, request

REQUEST_ID_HEADER = "X-Request-ID"
MAX_BODY_BYTES = 16 * 1024


def install_request_context(app: Flask) -> None:
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_BYTES

    @app.before_request
    def _set_request_id() -> None:
        raw_request_id = request.headers.get(REQUEST_ID_HEADER, "").strip()
        try:
            request_id = str(UUID(raw_request_id)) if raw_request_id else str(uuid4())
        except ValueError:
            request_id = str(uuid4())
        g.request_id = request_id

    @app.after_request
    def _add_request_id(response):
        response.headers[REQUEST_ID_HEADER] = g.request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.path.startswith(("/api/v1/auth/", "/api/v1/patients", "/internal/")):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


def create_app() -> Flask:
    from medplat.web import trust_forwarded_for

    from app import admin_patients, auth_routes, patients, service_routes
    from app.errors import register_error_handlers

    app = Flask(__name__, static_folder=None)

    trust_forwarded_for(app)
    install_request_context(app)
    register_error_handlers(app)

    for blueprint in (
        service_routes.health_bp,
        auth_routes.register_bp,
        auth_routes.login_bp,
        auth_routes.logout_bp,
        auth_routes.refresh_bp,
        service_routes.well_known_bp,
        admin_patients.admin_patients_bp,
        service_routes.users_internal_bp,
        patients.public,
        patients.internal,
    ):
        app.register_blueprint(blueprint)
    return app
