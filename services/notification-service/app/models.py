"""قاعدة notification_db: الاتصال بها، وجداولها كأصناف Python (كل صنف جدول، وكل خاصية عمود).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from medplat.config import database_settings
from medplat.db import created_at_column, Database, id_column, public_id_column, ref_column
from medplat.events import define_inbox_model


# ======== الاتصال بالقاعدة، وجدولا الأحداث (outbox / inbox)
# قاعدة بيانات notification-service: مستهلك فقط، فلها inbox ولا outbox لها (§9.1).

class Base(DeclarativeBase):
    pass


database = Database(database_settings("NOTIFICATION"))
InboxEvent = define_inbox_model(Base, "notification")
INBOX_CONSTRAINT = "uq_notification_inbox_event_id"


# ======== جداول الخدمة
# notification_db: إشعارات المستخدمين وحالة قراءتها (FR-NOT-01..08).
#
# لا تكتب أي خدمة أخرى هنا مباشرة (§13.1): الإشعارات تولد فقط من أحداث
# تصل من عمّال الخدمات الأخرى وتمر بالـ inbox، فلا يتكرر إشعار لنفس الحدث.

PRIORITIES = ("LOW", "NORMAL", "HIGH")


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    recipient_user_ref: Mapped[str] = ref_column()
    type: Mapped[str] = mapped_column(VARCHAR(48), nullable=False)
    title: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    message: Mapped[str] = mapped_column(VARCHAR(1000), nullable=False)
    priority: Mapped[str] = mapped_column(VARCHAR(8), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(VARCHAR(32), nullable=True)
    entity_ref: Mapped[str | None] = ref_column(nullable=True)
    source_event_id: Mapped[str] = ref_column()
    read_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_notifications_public_id"),
        UniqueConstraint("source_event_id", "recipient_user_ref", name="uq_notifications_event_recipient"),
        Index("idx_notifications_recipient_unread", "recipient_user_ref", "read_at", "created_at"),
        Index("idx_notifications_recipient_created", "recipient_user_ref", "created_at"),
        CheckConstraint("priority IN ('LOW', 'NORMAL', 'HIGH')", name="chk_notifications_priority"),
        CheckConstraint("CHAR_LENGTH(TRIM(title)) > 0", name="chk_notifications_title"),
    )
