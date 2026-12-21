from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import func, or_, select

from app.models import OutboxEvent, Patient, User
from app.db import transaction
from app.account_queries import RefreshSessionRepository, UserRepository
from medplat.web import Conflict, NotFound
from medplat.security import Principal
from medplat.util import to_iso_utc, utc_now

MANAGED_ROLE = "PATIENT"
STATUSES = ("ACTIVE", "SUSPENDED", "DEACTIVATED")
LOOKUP_MAX = 100


def _iso(value: datetime | None) -> str | None:
    return to_iso_utc(value) if value is not None else None


def format_account(user: User, *, full_name: str | None) -> dict[str, Any]:
    return {
        "id": user.public_id,
        "full_name": full_name,
        "email": user.email,
        "phone": user.phone,
        "status": user.status,
        "status_reason": user.status_reason,
        "status_changed_at": _iso(user.status_changed_at),
        "created_at": _iso(user.created_at),
    }


def _names(session, refs: list[str]) -> dict[str, str]:
    if not refs:
        return {}
    rows = session.execute(select(Patient.user_ref, Patient.full_name).where(Patient.user_ref.in_(refs))).all()
    return {ref: name for ref, name in rows}


def _with_name(session, user: User) -> dict[str, Any]:
    return format_account(user, full_name=_names(session, [user.public_id]).get(user.public_id))


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def summary() -> dict[str, int]:
    with transaction() as session:
        rows = session.execute(
            select(User.status, func.count()).where(User.role == MANAGED_ROLE).group_by(User.status)
        ).all()
    counts = {status: 0 for status in STATUSES}
    counts.update({status: int(count) for status, count in rows})
    return counts


def list_patients(*, status: str | None, query: str | None, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
    conditions = [User.role == MANAGED_ROLE]
    if status:
        conditions.append(User.status == status)
    if query:
        contains = f"%{_escape_like(query)}%"
        named = select(Patient.user_ref).where(Patient.full_name.like(contains, escape="\\"))
        conditions.append(
            or_(
                User.email.like(contains, escape="\\"),
                User.phone.like(contains, escape="\\"),
                User.public_id.in_(named),
            )
        )
    with transaction() as session:
        total = session.scalar(select(func.count()).select_from(User).where(*conditions)) or 0
        users = session.scalars(
            select(User).where(*conditions).order_by(User.created_at.desc(), User.id.desc()).limit(limit).offset(offset)
        ).all()
        names = _names(session, [user.public_id for user in users])
        return [format_account(user, full_name=names.get(user.public_id)) for user in users], int(total)


def _event(session, *, user: User, event_type: str, payload: dict[str, Any], principal: Principal, correlation_id: str | None, now: datetime) -> None:
    session.add(
        OutboxEvent(
            event_id=str(uuid4()),
            aggregate_type="USER",
            aggregate_id=user.public_id,
            event_type=event_type,
            version=1,
            correlation_id=correlation_id,
            causation_id=None,
            payload={"user_ref": user.public_id, "role": user.role, **payload, "actor": {"ref": principal.user_ref, "role": principal.role}},
            status="PENDING",
            attempts=0,
            occurred_at=now,
        )
    )


def _managed_for_update(session, public_id: str) -> User:
    user = UserRepository(session).get_by_public_id_for_update(public_id)
    if user is None or user.role != MANAGED_ROLE:
        raise NotFound("Patient account not found.", code="ACCOUNT_NOT_FOUND")
    return user


def suspend(public_id: str, *, reason: str, principal: Principal, correlation_id: str | None) -> dict[str, Any]:
    now = utc_now()
    with transaction() as session:
        user = _managed_for_update(session, public_id)
        if user.status != "ACTIVE":
            raise Conflict(
                f"Cannot suspend an account whose status is {user.status}.",
                code="ACCOUNT_STATUS_CONFLICT",
                details={"status": user.status},
            )
        user.status = "SUSPENDED"
        user.status_reason = reason
        user.status_changed_at = now
        RefreshSessionRepository(session).revoke_user(user.id, reason="ACCOUNT_SUSPENDED")
        _event(session, user=user, event_type="UserSuspended", payload={"reason": reason}, principal=principal, correlation_id=correlation_id, now=now)
        session.flush()
        return _with_name(session, user)


def reactivate(public_id: str, *, principal: Principal, correlation_id: str | None) -> dict[str, Any]:
    now = utc_now()
    with transaction() as session:
        user = _managed_for_update(session, public_id)
        if user.status != "SUSPENDED":
            raise Conflict(
                f"Cannot reactivate an account whose status is {user.status}.",
                code="ACCOUNT_STATUS_CONFLICT",
                details={"status": user.status},
            )
        user.status = "ACTIVE"
        user.status_reason = None
        user.status_changed_at = now
        _event(session, user=user, event_type="UserReactivated", payload={}, principal=principal, correlation_id=correlation_id, now=now)
        session.flush()
        return _with_name(session, user)


def contacts(refs: list[str]) -> list[dict[str, Any]]:
    if not refs:
        return []
    with transaction() as session:
        users = session.scalars(select(User).where(User.public_id.in_(refs))).all()
        return [
            {"user_ref": user.public_id, "email": user.email, "phone": user.phone, "role": user.role, "status": user.status}
            for user in users
        ]


def active_admins() -> list[str]:
    with transaction() as session:
        return list(
            session.scalars(
                select(User.public_id).where(User.role == "ADMIN", User.status == "ACTIVE").order_by(User.id)
            ).all()
        )
