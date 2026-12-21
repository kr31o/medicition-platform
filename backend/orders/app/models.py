from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Computed, ForeignKey, Index, Integer, JSON, UniqueConstraint
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, DECIMAL, INTEGER, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from medplat.config import database_settings
from medplat.db import (
    Database,
    allowed_values_sql,
    created_at_column,
    id_column,
    public_id_column,
    ref_column,
    updated_at_column,
)
from medplat.events import define_outbox_model


class Base(DeclarativeBase):
    pass


database = Database(database_settings("ORDERS"))
OutboxEvent = define_outbox_model(Base, "order")


PENDING = "PENDING"
DISPENSED = "DISPENSED"
REJECTED = "REJECTED"
CANCELLED = "CANCELLED"
IN_REVIEW = "IN_REVIEW"
QUOTED = "QUOTED"
ORDER_STATUSES = (IN_REVIEW, QUOTED, PENDING, DISPENSED, REJECTED, CANCELLED)

STANDARD = "STANDARD"
PRESCRIPTION = "PRESCRIPTION"
ORDER_KINDS = (STANDARD, PRESCRIPTION)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    kind: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    patient_user_ref: Mapped[str] = ref_column("patient_user_public_id", key="patient_user_ref")
    patient_name_snapshot: Mapped[str] = mapped_column(VARCHAR(120), nullable=False)
    pharmacy_ref: Mapped[str] = ref_column("pharmacy_public_id", key="pharmacy_ref")
    pharmacy_owner_user_ref: Mapped[str] = ref_column("pharmacy_owner_user_public_id", key="pharmacy_owner_user_ref")
    pharmacy_name_snapshot: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    status_reason: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    total_amount: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3, charset="ascii"), nullable=False)
    patient_note: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(VARCHAR(64, charset="ascii", collation="ascii_bin"), nullable=False)
    request_hash: Mapped[str] = mapped_column(CHAR(64, charset="ascii", collation="ascii_bin"), nullable=False)

    dispense_attempt_ref: Mapped[str | None] = ref_column("dispense_attempt_id", key="dispense_attempt_ref", nullable=True)
    dispense_attempt_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    deduction_ref: Mapped[str | None] = ref_column("deduction_id", key="deduction_ref", nullable=True)
    dispensed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", order_by="OrderItem.id", lazy="selectin"
    )
    missing_items: Mapped[list["OrderMissingItem"]] = relationship(order_by="OrderMissingItem.id", lazy="selectin")
    prescription: Mapped["OrderPrescription | None"] = relationship(lazy="selectin", uselist=False)

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_orders_public_id"),

        UniqueConstraint("patient_user_ref", "idempotency_key", name="uq_orders_patient_idempotency"),
        UniqueConstraint("deduction_ref", name="uq_orders_deduction_ref"),
        Index("idx_orders_pharmacy_status", "pharmacy_ref", "status", "created_at"),
        Index("idx_orders_patient_created", "patient_user_ref", "created_at"),
        Index("idx_orders_dispense_attempt", "dispense_attempt_ref"),
        CheckConstraint(allowed_values_sql("status", ORDER_STATUSES), name="chk_orders_status"),
        CheckConstraint(allowed_values_sql("kind", ORDER_KINDS), name="chk_orders_kind"),
        CheckConstraint(
            "kind = 'PRESCRIPTION' OR status NOT IN ('IN_REVIEW', 'QUOTED')", name="chk_orders_prescription_states"
        ),
        CheckConstraint("total_amount >= 0", name="chk_orders_total"),

        CheckConstraint(
            "(status = 'DISPENSED') = (deduction_id IS NOT NULL AND dispensed_at IS NOT NULL)",
            name="chk_orders_dispensed_state",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR (status_reason IS NOT NULL AND CHAR_LENGTH(TRIM(status_reason)) > 0)",
            name="chk_orders_rejection_reason",
        ),
        CheckConstraint(
            "(dispense_attempt_id IS NULL) = (dispense_attempt_at IS NULL)",
            name="chk_orders_dispense_attempt",
        ),
    )


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    order_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("orders.id", name="fk_order_items_order", ondelete="RESTRICT"),
        nullable=False,
    )
    medication_ref: Mapped[str] = ref_column("medication_public_id", key="medication_ref")
    brand_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    generic_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    strength: Mapped[str] = mapped_column(VARCHAR(50), nullable=False)
    dosage_form: Mapped[str] = mapped_column(VARCHAR(24), nullable=False)
    pack_size: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    pack_unit: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_snapshot: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    dose_plan: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    order: Mapped[Order] = relationship(back_populates="items")

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_order_items_public_id"),
        UniqueConstraint("order_id", "medication_ref", name="uq_order_items_order_medication"),
        CheckConstraint("quantity > 0", name="chk_order_items_quantity"),
        CheckConstraint("unit_price_snapshot >= 0", name="chk_order_items_unit_price"),
        CheckConstraint("line_total = quantity * unit_price_snapshot", name="chk_order_items_line_total"),
        CheckConstraint("pack_size > 0", name="chk_order_items_pack_size"),
    )


PRESCRIPTION_TYPES = ("image/jpeg", "image/png", "application/pdf")


class OrderPrescription(Base):

    __tablename__ = "order_prescriptions"

    id: Mapped[int] = id_column()
    order_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("orders.id", name="fk_order_prescriptions_order", ondelete="RESTRICT"),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(VARCHAR(200), nullable=False)
    content_type: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64, charset="ascii", collation="ascii_bin"), nullable=False)
    storage_key: Mapped[str] = mapped_column(VARCHAR(64, charset="ascii", collation="ascii_bin"), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("order_id", name="uq_order_prescriptions_order"),
        UniqueConstraint("storage_key", name="uq_order_prescriptions_storage_key"),
        CheckConstraint(allowed_values_sql("content_type", PRESCRIPTION_TYPES), name="chk_order_prescriptions_type"),
        CheckConstraint("size_bytes > 0", name="chk_order_prescriptions_size"),
    )


class OrderMissingItem(Base):

    __tablename__ = "order_missing_items"

    id: Mapped[int] = id_column()
    order_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("orders.id", name="fk_order_missing_items_order", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        Index("idx_order_missing_items_order", "order_id", "id"),
        CheckConstraint("CHAR_LENGTH(TRIM(name)) > 0", name="chk_order_missing_items_name"),
    )


class OrderStatusHistory(Base):

    __tablename__ = "order_status_history"

    id: Mapped[int] = id_column()
    order_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("orders.id", name="fk_order_status_history_order", ondelete="RESTRICT"),
        nullable=False,
    )
    from_status: Mapped[str | None] = mapped_column(VARCHAR(16), nullable=True)
    to_status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    actor_ref: Mapped[str | None] = ref_column("actor_user_public_id", key="actor_ref", nullable=True)
    actor_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)

    __table_args__ = (
        Index("idx_order_status_history_order", "order_id", "id"),
        CheckConstraint(allowed_values_sql("to_status", ORDER_STATUSES), name="chk_order_status_history_to"),
        CheckConstraint(
            "from_status IS NULL OR " + allowed_values_sql("from_status", ORDER_STATUSES), name="chk_order_status_history_from"
        ),
        CheckConstraint(
            "actor_role IN ('PATIENT', 'PHARMACY', 'ADMIN', 'SYSTEM')", name="chk_order_status_history_actor"
        ),
        CheckConstraint(
            "to_status <> 'REJECTED' OR (reason IS NOT NULL AND CHAR_LENGTH(TRIM(reason)) > 0)",
            name="chk_order_status_history_reason",
        ),
    )


SENDER_ROLES = ("PATIENT", "PHARMACY")


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    patient_user_ref: Mapped[str] = ref_column("patient_user_public_id", key="patient_user_ref")
    patient_name_snapshot: Mapped[str] = mapped_column(VARCHAR(120), nullable=False)
    pharmacy_ref: Mapped[str] = ref_column("pharmacy_public_id", key="pharmacy_ref")
    pharmacy_owner_user_ref: Mapped[str] = ref_column("pharmacy_owner_user_public_id", key="pharmacy_owner_user_ref")
    pharmacy_name_snapshot: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    order_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("orders.id", name="fk_conversations_order", ondelete="RESTRICT"),
        nullable=True,
    )
    thread_key: Mapped[int] = mapped_column(BIGINT(unsigned=True), Computed("(COALESCE(order_id, 0))", persisted=True))
    last_message_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    patient_last_read_id: Mapped[int | None] = mapped_column(BIGINT(unsigned=True), nullable=True)
    pharmacy_last_read_id: Mapped[int | None] = mapped_column(BIGINT(unsigned=True), nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_conversations_public_id"),
        UniqueConstraint("patient_user_ref", "pharmacy_ref", "thread_key", name="uq_conversations_thread"),
        Index("idx_conversations_order", "order_id"),
        Index("idx_conversations_patient_recent", "patient_user_ref", "last_message_at"),
        Index("idx_conversations_pharmacy_recent", "pharmacy_ref", "last_message_at"),
    )


class Message(Base):

    __tablename__ = "messages"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    conversation_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("conversations.id", name="fk_messages_conversation", ondelete="RESTRICT"),
        nullable=False,
    )
    sender_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    sender_user_ref: Mapped[str] = ref_column("sender_user_public_id", key="sender_user_ref")
    body: Mapped[str] = mapped_column(VARCHAR(1000), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_messages_public_id"),
        Index("idx_messages_conversation", "conversation_id", "id"),
        CheckConstraint(allowed_values_sql("sender_role", SENDER_ROLES), name="chk_messages_sender_role"),
        CheckConstraint("CHAR_LENGTH(TRIM(body)) > 0", name="chk_messages_body"),
    )
