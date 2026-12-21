from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from medplat.config import database_settings
from medplat.db import (
    Database,
    allowed_values_sql,
    created_at_column,
    id_column,
    public_id_column,
    ref_column,
)
from medplat.events import define_inbox_model


class Base(DeclarativeBase):
    pass


database = Database(database_settings("NOTIFICATION"))
InboxEvent = define_inbox_model(Base, "notification")
INBOX_CONSTRAINT = "uq_notification_inbox_event_id"


PRIORITIES = ("LOW", "NORMAL", "HIGH")


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    recipient_user_ref: Mapped[str] = ref_column("recipient_user_public_id", key="recipient_user_ref")
    type: Mapped[str] = mapped_column(VARCHAR(48), nullable=False)
    title: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    message: Mapped[str] = mapped_column(VARCHAR(1000), nullable=False)
    priority: Mapped[str] = mapped_column(VARCHAR(8), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(VARCHAR(32), nullable=True)
    entity_ref: Mapped[str | None] = ref_column("entity_public_id", key="entity_ref", nullable=True)
    source_event_id: Mapped[str] = ref_column("source_event_id", key="source_event_id")
    read_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_notifications_public_id"),
        UniqueConstraint("source_event_id", "recipient_user_ref", name="uq_notifications_event_recipient"),
        Index("idx_notifications_recipient_unread", "recipient_user_ref", "read_at", "created_at"),
        Index("idx_notifications_recipient_created", "recipient_user_ref", "created_at"),
        CheckConstraint(allowed_values_sql("priority", PRIORITIES), name="chk_notifications_priority"),
        CheckConstraint("CHAR_LENGTH(TRIM(title)) > 0", name="chk_notifications_title"),
    )
