from flask import Blueprint, g, jsonify, request, Response

from app.authentication import AuthService
from app.errors import ValidationError
from app.request_validation import LoginRequest, RefreshTokenRequest, RegisterRequest

register_bp = Blueprint("auth_register", __name__, url_prefix="/api/v1/auth")
login_bp = Blueprint("auth_login", __name__, url_prefix="/api/v1/auth")
refresh_bp = Blueprint("auth_refresh", __name__, url_prefix="/api/v1/auth")
logout_bp = Blueprint("auth_logout", __name__, url_prefix="/api/v1/auth")


def _read_request(form):
    if not request.is_json:
        raise ValidationError("Content-Type must be application/json.")
    payload = request.get_json(silent=True)
    if payload is None:
        raise ValidationError("Request body must be valid JSON.")
    try:
        return form.from_mapping(payload)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


@register_bp.post("/register")
def register():
    payload = _read_request(RegisterRequest)
    result = AuthService().register(
        payload,
        correlation_id=g.request_id,
        client_ip=request.remote_addr or "unknown",
    )
    return jsonify({"data": result, "request_id": g.request_id}), 201


@login_bp.post("/login")
def login():
    payload = _read_request(LoginRequest)
    result = AuthService().login(
        payload,
        correlation_id=g.request_id,
        client_ip=request.remote_addr or "unknown",
    )
    return jsonify({"data": result, "request_id": g.request_id}), 200


@refresh_bp.post("/refresh")
def refresh():
    payload = _read_request(RefreshTokenRequest)
    result = AuthService().refresh(
        payload.refresh_token,
        correlation_id=g.request_id,
        client_ip=request.remote_addr or "unknown",
    )
    return jsonify({"data": result, "request_id": g.request_id}), 200


@logout_bp.post("/logout")
def logout() -> Response:
    payload = _read_request(RefreshTokenRequest)
    AuthService().logout(payload.refresh_token, correlation_id=g.request_id)
    return Response(status=204)
