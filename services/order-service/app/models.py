"""قاعدة order_db: الاتصال بها، وجداولها كأصناف Python (كل صنف جدول، وكل خاصية عمود).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Computed, ForeignKey, Index, Integer, JSON, UniqueConstraint
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, DECIMAL, INTEGER, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from medplat.config import database_settings
from medplat.db import created_at_column, Database, id_column, public_id_column, ref_column, updated_at_column
from medplat.events import define_outbox_model


# ======== الاتصال بالقاعدة، وجدولا الأحداث (outbox / inbox)
# قاعدة بيانات order-service وجدول الـ outbox الخاص بها.

class Base(DeclarativeBase):
    pass


database = Database(database_settings("ORDER"))
OutboxEvent = define_outbox_model(Base, "order")


# ======== جداول الخدمة
# order_db: الطلبات وعناصرها وسجل حالتها (FR-ORD-01..16)، وصور الوصفات وما نقص منها،
# والمحادثات بين المريض والصيدلية [قرار المستخدم].
#
# الطلب يحفظ **لقطات** (snapshots) لا مراجع حية فقط: اسم الدواء وسعره
# وقت الطلب، واسم الصيدلية، واسم المريض. لو غيّرت الصيدلية السعر غدًا
# يبقى ما دفعه المريض كما هو (BR-013)، ولو أعاد الأدمن تسمية دواء يبقى
# الطلب القديم يقول ما طُلب فعلًا.

PENDING = "PENDING"
DISPENSED = "DISPENSED"
REJECTED = "REJECTED"
CANCELLED = "CANCELLED"
# [قرار المستخدم] طلب بصورة وصفة: الصيدلية تراجع الصورة (IN_REVIEW)، ثم تختار الأدوية من
# مخزونها وتعلّم الناقص فيصير عرضًا ينتظر موافقة المريض (QUOTED)، وبموافقته يصير PENDING
# كأي طلب: الصيدلية تقبله فيُصرف.
IN_REVIEW = "IN_REVIEW"
QUOTED = "QUOTED"
ORDER_STATUSES = (IN_REVIEW, QUOTED, PENDING, DISPENSED, REJECTED, CANCELLED)
FINAL_STATUSES = (DISPENSED, REJECTED, CANCELLED)

STANDARD = "STANDARD"
PRESCRIPTION = "PRESCRIPTION"
ORDER_KINDS = (STANDARD, PRESCRIPTION)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    kind: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    patient_user_ref: Mapped[str] = ref_column()
    patient_name_snapshot: Mapped[str] = mapped_column(VARCHAR(120), nullable=False)
    pharmacy_ref: Mapped[str] = ref_column()
    pharmacy_owner_user_ref: Mapped[str] = ref_column()
    pharmacy_name_snapshot: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    status_reason: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    total_amount: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3, charset="ascii"), nullable=False)
    patient_note: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(VARCHAR(64, charset="ascii", collation="ascii_bin"), nullable=False)
    request_hash: Mapped[str] = mapped_column(CHAR(64, charset="ascii", collation="ascii_bin"), nullable=False)
    # بروتوكول الصرف (سجل القرارات «ب»): المحاولة الجارية، ثم مرجع الخصم الذي التزم.
    dispense_attempt_ref: Mapped[str | None] = ref_column(nullable=True)
    dispense_attempt_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)
    deduction_ref: Mapped[str | None] = ref_column(nullable=True)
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
        # نفس المفتاح من نفس المريض = نفس الطلب، مهما أعاد العميل الإرسال (FR-ORD-02).
        UniqueConstraint("patient_user_ref", "idempotency_key", name="uq_orders_patient_idempotency"),
        UniqueConstraint("deduction_ref", name="uq_orders_deduction_ref"),
        Index("idx_orders_pharmacy_status", "pharmacy_ref", "status", "created_at"),
        Index("idx_orders_patient_created", "patient_user_ref", "created_at"),
        # المطابقة في pharmacy-service تسأل عن مئات المحاولات دفعة واحدة.
        Index("idx_orders_dispense_attempt", "dispense_attempt_ref"),
        CheckConstraint(_in("status", ORDER_STATUSES), name="chk_orders_status"),
        CheckConstraint(_in("kind", ORDER_KINDS), name="chk_orders_kind"),
        # مراجعة الوصفة وعرضها لطلب الوصفة وحده.
        CheckConstraint(
            "kind = 'PRESCRIPTION' OR status NOT IN ('IN_REVIEW', 'QUOTED')", name="chk_orders_prescription_states"
        ),
        CheckConstraint("total_amount >= 0", name="chk_orders_total"),
        # DISPENSED يعني حصرًا: خصم مخزون التزم ووقت صرف معروف (BR-012).
        CheckConstraint(
            "(status = 'DISPENSED') = (deduction_ref IS NOT NULL AND dispensed_at IS NOT NULL)",
            name="chk_orders_dispensed_state",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR (status_reason IS NOT NULL AND CHAR_LENGTH(TRIM(status_reason)) > 0)",
            name="chk_orders_rejection_reason",
        ),
        CheckConstraint(
            "(dispense_attempt_ref IS NULL) = (dispense_attempt_at IS NULL)",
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
    medication_ref: Mapped[str] = ref_column()
    brand_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    generic_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    strength: Mapped[str] = mapped_column(VARCHAR(50), nullable=False)
    dosage_form: Mapped[str] = mapped_column(VARCHAR(24), nullable=False)
    pack_size: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    pack_unit: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_snapshot: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    # [قرار المستخدم] طريقة الاستعمال كما يقترحها الصيدلي: تصل «أدويتي» جدولًا مقترحًا يفعّله
    # المريض. {"days_of_week": [...], "times": [{"time", "dose_amount"}], "duration_days", "instructions"}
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
    """[قرار المستخدم] صورة الوصفة المرفقة بطلب الوصفة: البيانات هنا، والملف على القرص.

    لا قراءة آلية للصورة (BR-004 ما زالت قائمة: لا OCR): الصيدلي يقرؤها بعينه.
    """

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
        CheckConstraint(_in("content_type", PRESCRIPTION_TYPES), name="chk_order_prescriptions_type"),
        CheckConstraint("size_bytes > 0", name="chk_order_prescriptions_size"),
    )


class OrderMissingItem(Base):
    """[قرار المستخدم] دواء في الوصفة لا يتوفر في الصيدلية، كما كتبه الصيدلي في العرض."""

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
    """سجل إضافة فقط لكل انتقال (FR-ORD-05، BR-026)."""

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
    actor_ref: Mapped[str | None] = ref_column(nullable=True)
    actor_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)

    __table_args__ = (
        Index("idx_order_status_history_order", "order_id", "id"),
        CheckConstraint(_in("to_status", ORDER_STATUSES), name="chk_order_status_history_to"),
        CheckConstraint(
            "from_status IS NULL OR " + _in("from_status", ORDER_STATUSES), name="chk_order_status_history_from"
        ),
        CheckConstraint(
            "actor_role IN ('PATIENT', 'PHARMACY', 'ADMIN', 'SYSTEM')", name="chk_order_status_history_actor"
        ),
        # السجل للإضافة فقط: رفض بلا سبب لا يمكن تصحيحه لاحقًا.
        CheckConstraint(
            "to_status <> 'REJECTED' OR (reason IS NOT NULL AND CHAR_LENGTH(TRIM(reason)) > 0)",
            name="chk_order_status_history_reason",
        ),
    )


# ======== المحادثات [قرار المستخدم]
# محادثة بين مريض وصيدلية: واحدة عامة لكل مريض وصيدلية، وواحدة لكل طلب. الرسائل إضافة فقط
# (لا تعديل ولا حذف)، وما قرأه كل طرف آخر رسالة رآها.

SENDER_ROLES = ("PATIENT", "PHARMACY")


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    patient_user_ref: Mapped[str] = ref_column()
    patient_name_snapshot: Mapped[str] = mapped_column(VARCHAR(120), nullable=False)
    pharmacy_ref: Mapped[str] = ref_column()
    pharmacy_owner_user_ref: Mapped[str] = ref_column()
    pharmacy_name_snapshot: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    order_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("orders.id", name="fk_conversations_order", ondelete="RESTRICT"),
        nullable=True,
    )
    # 0 للمحادثة العامة، ومعرّف الطلب لمحادثة الطلب: القيد الفريد عليه مع الطرفين = محادثة
    # عامة واحدة لكل مريض وصيدلية، ومحادثة واحدة لكل طلب، حتى مع طلبين متزامنين.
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
    """رسالة في محادثة — إضافة فقط (setup.py يمنح INSERT و SELECT وحدهما)."""

    __tablename__ = "messages"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    conversation_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("conversations.id", name="fk_messages_conversation", ondelete="RESTRICT"),
        nullable=False,
    )
    sender_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    sender_user_ref: Mapped[str] = ref_column()
    body: Mapped[str] = mapped_column(VARCHAR(1000), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_messages_public_id"),
        Index("idx_messages_conversation", "conversation_id", "id"),
        CheckConstraint(_in("sender_role", SENDER_ROLES), name="chk_messages_sender_role"),
        CheckConstraint("CHAR_LENGTH(TRIM(body)) > 0", name="chk_messages_body"),
    )
