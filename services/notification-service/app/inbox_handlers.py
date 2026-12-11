"""من الحدث إلى صفوف الإشعارات، داخل transaction صف الـ inbox (FR-NOT-08)."""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Notification
from app.templates import ADMINS, BUILDERS
from medplat.web import DependencyUnavailable
from medplat.events import EventEnvelope
from medplat.internal import InternalClient
from medplat.util import utc_now

logger = logging.getLogger(__name__)


def medication_name(ref: str) -> str | None:
    """اسم الدواء لنص الإشعار — أفضل جهد: إن تعطل الكتالوج يُرسل الإشعار بنص عام."""
    try:
        response = InternalClient("medication", timeout=(1.0, 2.0)).post(
            "/internal/v1/medications/lookup", json={"ids": [ref]}
        )
    except DependencyUnavailable:
        return None
    items = response.data.get("items", []) if response.ok else []
    return f"{items[0]['brand_name']} {items[0]['strength']}" if items else None


def admin_refs() -> list[str]:
    """[قرار المستخدم] حسابات الأدمن الفعّالة. تعذّر السؤال يُفشل معالجة الحدث، فيُعاد لاحقًا ولا يضيع."""
    response = InternalClient("auth").get("/internal/v1/users/admins")
    if not response.ok:
        raise DependencyUnavailable("Administrator accounts could not be loaded right now.")
    return list(response.data.get("items", []))


def _handler(key: str) -> Callable[[Session, EventEnvelope], None]:
    build = BUILDERS[key]

    def handle(session: Session, envelope: EventEnvelope) -> None:
        for draft in build(envelope, medication_name):
            if draft.type == "NEW_MESSAGE" and _merge_unread(session, draft):
                continue
            for recipient in admin_refs() if draft.recipient_user_ref == ADMINS else [draft.recipient_user_ref]:
                _add(session, envelope, draft, recipient)

    return handle


def _add(session: Session, envelope: EventEnvelope, draft, recipient: str) -> None:
    session.add(
        Notification(
            recipient_user_ref=recipient,
            type=draft.type,
            title=draft.title,
            message=draft.message[:1000],
            priority=draft.priority,
            entity_type=draft.entity_type,
            entity_ref=draft.entity_ref,
            source_event_id=envelope.event_id,
        )
    )


HANDLERS = {key: _handler(key) for key in BUILDERS}


def _merge_unread(session: Session, draft) -> bool:
    """[قرار المستخدم] رسائل المحادثة الواحدة: إشعار واحد غير مقروء يحمل آخر رسالة، لا إشعار لكل رسالة."""
    existing = session.scalar(
        select(Notification)
        .where(
            Notification.recipient_user_ref == draft.recipient_user_ref,
            Notification.entity_type == draft.entity_type,
            Notification.entity_ref == draft.entity_ref,
            Notification.type == draft.type,
            Notification.read_at.is_(None),
        )
        .order_by(Notification.id.desc())
        .limit(1)
        .with_for_update()
    )
    if existing is None:
        return False
    existing.title = draft.title
    existing.message = draft.message[:1000]
    existing.created_at = utc_now()
    return True
