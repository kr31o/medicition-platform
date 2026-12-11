"""واجهات notification-service — كل مستخدم يرى إشعاراته فقط (FR-NOT-02).

    GET  /api/v1/notifications?unread=true       إشعاراتي
    GET  /api/v1/notifications/unread-count      عدد غير المقروء (لشارة الجرس)
    POST /api/v1/notifications/<id>/read         تعليم كمقروء (FR-NOT-06)
    POST /api/v1/notifications/read-all          تعليم الكل كمقروء
"""

from __future__ import annotations

from typing import Any

from flask import Blueprint, request
from sqlalchemy import func, select, update

from app.models import database, Notification
from medplat.web import NotFound, ok, page
from medplat.security import current_principal, require_auth
from medplat.util import utc_now
from medplat.validation import Fields, page_params

notifications = Blueprint("notifications", __name__, url_prefix="/api/v1/notifications")


def _view(row: Notification) -> dict[str, Any]:
    return {
        "id": row.public_id,
        "type": row.type,
        "title": row.title,
        "message": row.message,
        "priority": row.priority,
        "entity_type": row.entity_type,
        "entity_id": row.entity_ref,
        "read_at": row.read_at,
        "created_at": row.created_at,
    }


@notifications.get("")
@require_auth()
def list_notifications():
    fields = Fields(request.args, allowed=("unread", "limit", "offset"))
    unread = fields.boolean("unread", required=False, default=False)
    fields.raise_if_invalid()
    limit, offset = page_params()
    conditions = [Notification.recipient_user_ref == current_principal().user_ref]
    if unread:
        conditions.append(Notification.read_at.is_(None))
    with database.transaction() as session:
        total = session.scalar(select(func.count()).select_from(Notification).where(*conditions)) or 0
        rows = session.scalars(
            select(Notification).where(*conditions).order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit).offset(offset)
        ).all()
        return page([_view(r) for r in rows], total=int(total), limit=limit, offset=offset)


@notifications.get("/unread-count")
@require_auth()
def unread_count():
    with database.transaction() as session:
        count = session.scalar(
            select(func.count()).select_from(Notification).where(
                Notification.recipient_user_ref == current_principal().user_ref, Notification.read_at.is_(None)
            )
        )
    return ok({"unread": int(count or 0)})


@notifications.post("/<uuid:notification_id>/read")
@require_auth()
def mark_read(notification_id):
    user_ref = current_principal().user_ref
    with database.transaction() as session:
        row = session.scalar(
            select(Notification).where(
                Notification.public_id == str(notification_id), Notification.recipient_user_ref == user_ref
            )
        )
        if row is None:
            raise NotFound("Notification not found.", code="NOTIFICATION_NOT_FOUND")
        # idempotent: القراءة الثانية لا تغيّر وقت القراءة الأول.
        session.execute(
            update(Notification)
            .where(Notification.id == row.id, Notification.read_at.is_(None))
            .values(read_at=utc_now())
            .execution_options(synchronize_session=False)
        )
        session.refresh(row)
        return ok(_view(row))


@notifications.post("/read-all")
@require_auth()
def mark_all_read():
    with database.transaction() as session:
        result = session.execute(
            update(Notification)
            .where(Notification.recipient_user_ref == current_principal().user_ref, Notification.read_at.is_(None))
            .values(read_at=utc_now())
            .execution_options(synchronize_session=False)
        )
    return ok({"marked": result.rowcount})
