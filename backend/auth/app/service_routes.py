from flask import Blueprint, jsonify

from app import account_admin
from app.db import check_database_connection
from app.security import check_jwt_keys, public_jwk
from medplat.internal import require_internal
from medplat.validation import Fields, json_body
from medplat.web import ok

health_bp = Blueprint("health", __name__)


@health_bp.get("/health")
def health():
    return jsonify({"status": "ok", "service": "auth-service"}), 200


@health_bp.get("/ready")
def ready():
    database_ok = check_database_connection()
    jwt_keys_ok = check_jwt_keys()
    all_ready = database_ok and jwt_keys_ok

    return (
        jsonify(
            {
                "status": "ready" if all_ready else "degraded",
                "service": "auth-service",
                "database": "ok" if database_ok else "unavailable",
                "jwt_keys": "ok" if jwt_keys_ok else "unavailable",
            }
        ),
        200 if all_ready else 503,
    )


well_known_bp = Blueprint("well_known", __name__)


@well_known_bp.get("/.well-known/jwks.json")
def jwks():
    return jsonify({"keys": [public_jwk()]})


users_internal_bp = Blueprint("auth_users_internal", __name__, url_prefix="/internal/v1/users")


@users_internal_bp.post("/contacts")
@require_internal
def contacts():
    fields = Fields(json_body(), allowed=("user_refs",))
    raw_refs = fields.items("user_refs", max_items=account_admin.LOOKUP_MAX)
    refs: list[str] = []
    for index, raw in enumerate(raw_refs):
        child = Fields({"ref": raw}, prefix=f"user_refs[{index}].")
        value = child.uuid("ref")
        fields.absorb(child)
        if value:
            refs.append(value)
    fields.raise_if_invalid()
    return ok({"items": account_admin.contacts(refs)})


@users_internal_bp.get("/admins")
@require_internal
def admins():
    return ok({"items": account_admin.active_admins()})
