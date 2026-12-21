from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from medplat.util import utc_now

from app.config import get_settings
from app.request_validation import LoginRequest, RegisterRequest
from app.db import transaction
from app.errors import (
    AccountSuspendedError,
    ConflictError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    RateLimitedError,
)
from app.models import OutboxEvent, RefreshSession, User
from app.account_queries import (
    consume_rate_limit,
    RefreshSessionRepository,
    UserRepository,
)
from app.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    needs_rehash,
    rate_limit_key,
    verify_password_for_login,
)


def _is_duplicate_user_error(error: IntegrityError) -> bool:
    message = str(getattr(error, "orig", error))
    return any(
        constraint in message
        for constraint in (
            "uq_users_email",
            "uq_users_phone",
            "uq_users_public_id",
        )
    )


def _security_event(
    session,
    *,
    user: User,
    event_type: str,
    correlation_id: str | None,
    payload: dict[str, object],
    now: datetime,
    actor_role: str | None = None,
) -> None:
    body = dict(payload)
    body["actor"] = {"ref": user.public_id if actor_role is None else None, "role": actor_role or user.role}
    session.add(
        OutboxEvent(
            event_id=str(uuid4()),
            aggregate_type="USER",
            aggregate_id=user.public_id,
            event_type=event_type,
            version=1,
            correlation_id=correlation_id,
            causation_id=None,
            payload=body,
            status="PENDING",
            attempts=0,
            occurred_at=now,
        )
    )


class AuthService:

    def register(
        self,
        request: RegisterRequest,
        *,
        correlation_id: str,
        client_ip: str,
    ) -> dict[str, str]:
        settings = get_settings()

        if not consume_rate_limit(
            scope="register-ip",
            key_hash=rate_limit_key(scope="register-ip", value=client_ip),
            limit=settings.register_rate_limit,
            window_seconds=settings.register_rate_window_seconds,
            now=utc_now(),
        ):
            raise RateLimitedError("Too many registration attempts. Please try again later.")

        public_id = str(uuid4())
        role = request.account_type.value
        password_hash = hash_password(request.password)
        now = utc_now()

        try:
            with transaction() as session:
                user_repository = UserRepository(session)

                if request.email is not None and user_repository.get_by_email(request.email):
                    raise ConflictError("An account with this email already exists.")

                if request.phone is not None and user_repository.get_by_phone(request.phone):
                    raise ConflictError("An account with this phone already exists.")

                user = User(
                    public_id=public_id,
                    email=request.email,
                    phone=request.phone,
                    password_hash=password_hash,
                    role=role,
                    status="ACTIVE",
                )
                user_repository.add(user)
                session.add(
                    OutboxEvent(
                        event_id=str(uuid4()),
                        aggregate_type="USER",
                        aggregate_id=public_id,
                        event_type="UserRegistered",
                        version=1,
                        correlation_id=correlation_id,
                        causation_id=None,
                        payload={
                            "user_public_id": public_id,
                            "role": role,
                            "status": "ACTIVE",
                        },
                        status="PENDING",
                        attempts=0,
                        occurred_at=now,
                    )
                )
                session.flush()
        except IntegrityError as exc:
            if _is_duplicate_user_error(exc):
                raise ConflictError("An account with the supplied contact already exists.") from exc
            raise

        return {"user_id": public_id, "role": role, "status": "ACTIVE"}

    def login(
        self,
        request: LoginRequest,
        *,
        client_ip: str,
        correlation_id: str | None = None,
    ) -> dict[str, object]:
        settings = get_settings()
        now = utc_now()

        if not consume_rate_limit(
            scope="login-ip",
            key_hash=rate_limit_key(scope="login-ip", value=client_ip),
            limit=settings.login_rate_limit,
            window_seconds=settings.login_rate_window_seconds,
            now=now,
        ):
            raise RateLimitedError("Too many login attempts. Please try again later.")

        if not consume_rate_limit(
            scope="login-identifier",
            key_hash=rate_limit_key(scope="login-identifier", value=request.identifier),
            limit=settings.login_identifier_rate_limit,
            window_seconds=settings.login_identifier_rate_window_seconds,
            now=now,
        ):
            raise RateLimitedError("Too many login attempts. Please try again later.")

        refresh_token, refresh_token_hash = generate_refresh_token()
        refresh_expires_at = now + timedelta(days=settings.jwt_refresh_token_days)
        by_email = "@" in request.identifier

        with transaction() as session:
            repository = UserRepository(session)
            user = (
                repository.get_by_email_for_update(request.identifier)
                if by_email
                else repository.get_by_phone_for_update(request.identifier)
            )

            password_valid = verify_password_for_login(
                user.password_hash if user is not None else None,
                request.password,
            )
            if not password_valid:
                raise InvalidCredentialsError("Invalid credentials.")

            if user.status == "SUSPENDED":
                raise AccountSuspendedError(user.status_reason)

            if user.status != "ACTIVE":
                raise InvalidCredentialsError("Invalid credentials.")

            if needs_rehash(user.password_hash):
                user.password_hash = hash_password(request.password)

            RefreshSessionRepository(session).add(
                RefreshSession(
                    public_id=str(uuid4()),
                    family_id=str(uuid4()),
                    user_id=user.id,
                    token_hash=refresh_token_hash,
                    expires_at=refresh_expires_at,
                    revoked_at=None,
                    replaced_by_id=None,
                    revoked_reason=None,
                    last_used_at=None,
                )
            )

            _security_event(
                session,
                user=user,
                event_type="UserLoggedIn",
                correlation_id=correlation_id,
                payload={"user_public_id": user.public_id, "role": user.role},
                now=now,
            )
            session.flush()

            access_token = create_access_token(
                user_public_id=user.public_id,
                role=user.role,
            )

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "Bearer",
                "expires_in": settings.jwt_access_token_minutes * 60,
                "refresh_expires_in": settings.jwt_refresh_token_days * 24 * 60 * 60,
                "user": {
                    "id": user.public_id,
                    "role": user.role,
                },
            }

    def refresh(
        self,
        raw_refresh_token: str,
        *,
        client_ip: str,
        correlation_id: str | None = None,
    ) -> dict[str, object]:
        settings = get_settings()
        token_hash = hash_refresh_token(raw_refresh_token)
        now = utc_now()

        if not consume_rate_limit(
            scope="refresh-ip",
            key_hash=rate_limit_key(scope="refresh-ip", value=client_ip),
            limit=settings.refresh_rate_limit,
            window_seconds=settings.refresh_rate_window_seconds,
            now=now,
        ):
            raise RateLimitedError("Too many refresh attempts. Please try again later.")

        if not consume_rate_limit(
            scope="refresh-token",
            key_hash=rate_limit_key(scope="refresh-token", value=token_hash),
            limit=settings.refresh_token_rate_limit,
            window_seconds=settings.refresh_token_rate_window_seconds,
            now=now,
        ):
            raise RateLimitedError("Too many refresh attempts. Please try again later.")

        new_raw_token, new_token_hash = generate_refresh_token()

        rejected = False
        result: dict[str, object] = {}

        with transaction() as session:
            refresh_repository = RefreshSessionRepository(session)
            user_repository = UserRepository(session)

            owner_id = refresh_repository.owner_of_token_hash(token_hash)
            locked_owner = user_repository.get_by_id_for_update(owner_id) if owner_id is not None else None
            current = refresh_repository.get_by_token_hash_for_update(token_hash)
            now = utc_now()

            if current is None:
                rejected = True
            elif current.revoked_at is not None:
                if current.replaced_by_id is not None or current.revoked_reason == "ROTATED":
                    refresh_repository.revoke_family(
                        current.family_id,
                        reason="REFRESH_TOKEN_REUSE_DETECTED",
                    )
                    owner = locked_owner
                    if owner is None or owner.id != current.user_id:
                        owner = user_repository.get_by_id(current.user_id)
                    if owner is not None:
                        _security_event(
                            session,
                            user=owner,
                            event_type="RefreshTokenReuseDetected",
                            correlation_id=correlation_id,
                            payload={
                                "user_public_id": owner.public_id,
                                "family_ref": current.family_id,
                                "reason": "REFRESH_TOKEN_REUSE_DETECTED",
                            },
                            now=now,
                            actor_role="SYSTEM",
                        )
                rejected = True
            elif current.expires_at <= now:
                current.revoked_at = func.utc_timestamp(6)
                current.revoked_reason = "EXPIRED"
                rejected = True
            else:
                user = locked_owner
                if user is None or user.id != current.user_id:
                    user = user_repository.get_by_id_for_update(current.user_id)
                if user is None or user.status != "ACTIVE":
                    refresh_repository.revoke_user(current.user_id, reason="ACCOUNT_NOT_ACTIVE")
                    rejected = True
                else:
                    replacement = RefreshSession(
                        public_id=str(uuid4()),
                        family_id=current.family_id,
                        user_id=current.user_id,
                        token_hash=new_token_hash,
                        expires_at=now + timedelta(days=settings.jwt_refresh_token_days),
                        revoked_at=None,
                        replaced_by_id=None,
                        revoked_reason=None,
                        last_used_at=None,
                    )
                    refresh_repository.add(replacement)
                    session.flush()

                    current.replaced_by_id = replacement.id
                    current.revoked_at = func.utc_timestamp(6)
                    current.revoked_reason = "ROTATED"
                    current.last_used_at = func.utc_timestamp(6)

                    result = {
                        "access_token": create_access_token(
                            user_public_id=user.public_id,
                            role=user.role,
                        ),
                        "refresh_token": new_raw_token,
                        "token_type": "Bearer",
                        "expires_in": settings.jwt_access_token_minutes * 60,
                        "refresh_expires_in": settings.jwt_refresh_token_days * 24 * 60 * 60,
                        "user": {"id": user.public_id, "role": user.role},
                    }

        if rejected:
            raise InvalidRefreshTokenError("Refresh token is invalid.")
        return result

    def logout(self, raw_refresh_token: str, *, correlation_id: str) -> None:
        token_hash = hash_refresh_token(raw_refresh_token)
        now = utc_now()

        with transaction() as session:
            refresh_repository = RefreshSessionRepository(session)
            user_repository = UserRepository(session)

            current = refresh_repository.get_by_token_hash_for_update(token_hash)
            if current is None or current.revoked_at is not None:
                return

            if current.expires_at <= now:
                return

            user = user_repository.get_by_id(current.user_id)
            if user is None:
                return

            refresh_repository.revoke_family(current.family_id, reason="USER_LOGOUT")

            session.add(
                OutboxEvent(
                    event_id=str(uuid4()),
                    aggregate_type="USER",
                    aggregate_id=user.public_id,
                    event_type="UserLoggedOut",
                    version=1,
                    correlation_id=correlation_id,
                    causation_id=None,
                    payload={
                        "user_public_id": user.public_id,
                        "role": user.role,
                        "family_id": current.family_id,
                        "reason": "USER_LOGOUT",
                    },
                    status="PENDING",
                    attempts=0,
                    occurred_at=now,
                )
            )

            session.flush()
