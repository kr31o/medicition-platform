from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.db import transaction
from app.models import RefreshSession, User


class UserRepository:

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, user_id: int) -> User | None:
        statement = select(User).where(User.id == user_id)
        return self._session.scalar(statement)

    def get_by_id_for_update(self, user_id: int) -> User | None:
        statement = select(User).where(User.id == user_id).with_for_update()
        return self._session.scalar(statement)

    def get_by_public_id_for_update(self, public_id: str) -> User | None:
        statement = select(User).where(User.public_id == public_id).with_for_update()
        return self._session.scalar(statement)

    def get_by_email(self, email: str) -> User | None:
        statement = select(User).where(User.email == email)
        return self._session.scalar(statement)

    def get_by_phone(self, phone: str) -> User | None:
        statement = select(User).where(User.phone == phone)
        return self._session.scalar(statement)

    def get_by_email_for_update(self, email: str) -> User | None:
        statement = select(User).where(User.email == email).with_for_update()
        return self._session.scalar(statement)

    def get_by_phone_for_update(self, phone: str) -> User | None:
        statement = select(User).where(User.phone == phone).with_for_update()
        return self._session.scalar(statement)

    def add(self, user: User) -> User:
        self._session.add(user)
        return user


class RefreshSessionRepository:

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_token_hash_for_update(self, token_hash: str) -> RefreshSession | None:
        statement = (
            select(RefreshSession)
            .where(RefreshSession.token_hash == token_hash)
            .with_for_update()
        )
        return self._session.scalar(statement)

    def owner_of_token_hash(self, token_hash: str) -> int | None:
        return self._session.scalar(select(RefreshSession.user_id).where(RefreshSession.token_hash == token_hash))

    def add(self, refresh_session: RefreshSession) -> RefreshSession:
        self._session.add(refresh_session)
        return refresh_session

    def _revoke_active(self, condition, reason: str) -> int:
        statement = (
            update(RefreshSession)
            .where(condition, RefreshSession.revoked_at.is_(None))
            .values(revoked_at=func.utc_timestamp(6), revoked_reason=reason)
            .execution_options(synchronize_session="fetch")
        )
        result = self._session.execute(statement)
        return int(result.rowcount or 0)

    def revoke_family(self, family_id: str, *, reason: str) -> int:
        return self._revoke_active(RefreshSession.family_id == family_id, reason)

    def revoke_user(self, user_id: int, *, reason: str) -> int:
        return self._revoke_active(RefreshSession.user_id == user_id, reason)


class RateLimitRepository:

    def __init__(self, session: Session) -> None:
        self._session = session

    def consume(
        self,
        *,
        scope: str,
        key_hash: str,
        limit: int,
        window_seconds: int,
        now: datetime,
    ) -> bool:
        expires_at = now + timedelta(seconds=window_seconds)

        self._session.execute(
            text(
                """
                INSERT INTO auth_rate_limits
                    (scope, key_hash, window_started_at,
                     request_count, request_limit, window_seconds, expires_at)
                VALUES
                    (:scope, :key_hash, :now,
                     1, :request_limit, :window_seconds, :expires_at)
                ON DUPLICATE KEY UPDATE
                    window_started_at = IF(expires_at <= :now, :now, window_started_at),
                    request_count     = IF(expires_at <= :now, 1, request_count + 1),
                    request_limit     = :request_limit,
                    window_seconds    = :window_seconds,
                    expires_at        = IF(expires_at <= :now, :expires_at, expires_at)
                """
            ),
            {
                "scope": scope,
                "key_hash": key_hash,
                "now": now,
                "request_limit": limit,
                "window_seconds": window_seconds,
                "expires_at": expires_at,
            },
        )

        current = self._session.execute(
            text(
                "SELECT request_count FROM auth_rate_limits "
                "WHERE scope = :scope AND key_hash = :key_hash"
            ),
            {"scope": scope, "key_hash": key_hash},
        ).scalar_one()

        return int(current) <= limit


def consume_rate_limit(
    *,
    scope: str,
    key_hash: str,
    limit: int,
    window_seconds: int,
    now: datetime,
) -> bool:
    with transaction() as session:
        return RateLimitRepository(session).consume(
            scope=scope,
            key_hash=key_hash,
            limit=limit,
            window_seconds=window_seconds,
            now=now,
        )
