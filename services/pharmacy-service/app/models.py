"""قاعدة pharmacy_db: الاتصال بها، وجداولها كأصناف Python (كل صنف جدول، وكل خاصية عمود).

الصيدليات وصيادلتها ووثائقها وسجل حالتها، ومخزون كل صيدلية وحركاته.
"""

from __future__ import annotations

from datetime import datetime, time
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, Computed, ForeignKey, Index, Integer, text, UniqueConstraint
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, DECIMAL, INTEGER, TIME, TINYINT, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from medplat.config import database_settings
from medplat.db import created_at_column, Database, id_column, public_id_column, ref_column, updated_at_column
from medplat.events import define_outbox_model


# ======== الاتصال بالقاعدة، وجدولا الأحداث (outbox / inbox)
# قاعدة بيانات pharmacy-service وجدول الـ outbox الخاص بها.

class Base(DeclarativeBase):
    pass


database = Database(database_settings("PHARMACY"))
OutboxEvent = define_outbox_model(Base, "pharmacy")


# ======== جداول الخدمة
# pharmacy_db: الصيدلية وصيادلتها ووثائقها وسجل حالتها (FR-PHARM-01..08).
#
# الصيدلية هي الـ tenant. `owner_user_ref` يربطها بحساب Auth بدور
# PHARMACY، وهو ما تستعمله بقية الخدمات لتعرف "أي صيدلية يملكها صاحب هذا
# الـ token" (BR-010). الموقع هو الحالي فقط: عمودان يُستبدلان عند
# التعديل، ولا جدول تاريخ للموقع (FR-PHARM-08، BR-006).

PENDING_APPROVAL = "PENDING_APPROVAL"
ACTIVE = "ACTIVE"
REJECTED = "REJECTED"
SUSPENDED = "SUSPENDED"
PHARMACY_STATUSES = (PENDING_APPROVAL, ACTIVE, REJECTED, SUSPENDED)

DOCUMENT_TYPES = ("PHARMACY_LICENSE", "COMMERCIAL_REGISTRATION", "PHARMACIST_LICENSE", "OTHER")
DOCUMENT_CONTENT_TYPES = ("application/pdf", "image/png", "image/jpeg")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


# [قرار صاحب المشروع] رقم ترخيص الصيدلية ورقم مزاولة الصيدلي يولّدهما النظام ولا يكتبهما
# أحد: PH-000012 و RX-000034. الرقم مأخوذ من رقم الصف، فهو فريد بلا عدّاد منفصل ولا
# سباق بين طلبين متزامنين. الصف يُدرج بقيمة مؤقتة ثم يأخذ رقمه في نفس الـ transaction.
# ما يثبت الترخيص فعلًا هو وثيقة الرخصة التي ترفعها الصيدلية ويراجعها الأدمن.
PHARMACY_NUMBER_PREFIX = "PH"
PHARMACIST_NUMBER_PREFIX = "RX"


def temporary_number() -> str:
    return f"TMP-{uuid4().hex}"


def system_number(prefix: str, row_id: int) -> str:
    return f"{prefix}-{row_id:06d}"


class Pharmacy(Base):
    __tablename__ = "pharmacies"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    owner_user_ref: Mapped[str] = ref_column()
    name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    license_number: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    # يولّده النظام (system_number). القيد الفريد على غير المرفوضة بقي من أيام كان
    # الرقم يُكتب باليد، ويحمي أرقام الصيدليات المسجلة قبل هذا القرار.
    license_key: Mapped[str | None] = mapped_column(
        VARCHAR(64), Computed("IF(status = 'REJECTED', NULL, license_number)", persisted=True), nullable=True
    )
    phone: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    city: Mapped[str] = mapped_column(VARCHAR(100), nullable=False)
    address_line: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    latitude: Mapped[Decimal] = mapped_column(DECIMAL(9, 6), nullable=False)
    longitude: Mapped[Decimal] = mapped_column(DECIMAL(9, 6), nullable=False)
    # [قرار المستخدم] الدوام: وقت فتح وإغلاق واحد لكل الأيام (أو 24 ساعة)، وأيام عطلة.
    # إغلاق قبل الفتح (18:00 → 02:00) = دوام يعبر منتصف الليل. صيدليات ما قبل هذه الميزة:
    # بلا أوقات (NULL) حتى يكتبها صاحبها.
    opens_at: Mapped[time | None] = mapped_column(TIME, nullable=True)
    closes_at: Mapped[time | None] = mapped_column(TIME, nullable=True)
    open_24h: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    # أيام العطلة: بت لكل يوم ISO (الاثنين 1 = البت 0 … الأحد 7 = البت 6).
    closed_days: Mapped[int] = mapped_column(TINYINT(unsigned=True), nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(
        VARCHAR(24), nullable=False, server_default=text(f"'{PENDING_APPROVAL}'")
    )
    status_reason: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    status_changed_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pharmacies_public_id"),
        # حساب صيدلية واحد = صيدلية واحدة. هذا ما يجعل تحديد الـ tenant
        # من الـ token وحده ممكنًا دون أن يرسل العميل أي معرّف.
        UniqueConstraint("owner_user_ref", name="uq_pharmacies_owner_user_ref"),
        UniqueConstraint("license_key", name="uq_pharmacies_license_key"),
        # البحث القريب يبدأ بمربع إحداثيات حول المريض على الصيدليات النشطة.
        Index("idx_pharmacies_status_location", "status", "latitude", "longitude"),
        Index("idx_pharmacies_status_created", "status", "created_at"),
        CheckConstraint(_in("status", PHARMACY_STATUSES), name="chk_pharmacies_status"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="chk_pharmacies_latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="chk_pharmacies_longitude"),
        CheckConstraint("CHAR_LENGTH(TRIM(name)) > 0", name="chk_pharmacies_name"),
        CheckConstraint("CHAR_LENGTH(TRIM(license_number)) > 0", name="chk_pharmacies_license_number"),
        # يوم واحد على الأقل مفتوح.
        CheckConstraint("closed_days < 127", name="chk_pharmacies_closed_days"),
        CheckConstraint(
            "(open_24h = 1 AND opens_at IS NULL AND closes_at IS NULL) OR "
            "(open_24h = 0 AND ((opens_at IS NULL AND closes_at IS NULL) OR "
            "(opens_at IS NOT NULL AND closes_at IS NOT NULL AND opens_at <> closes_at)))",
            name="chk_pharmacies_hours",
        ),
        # الرفض والإيقاف بلا سبب مكتوب غير مقبولين: صاحب الصيدلية يجب أن
        # يعرف لماذا، والسبب يُحفظ في سجل حالة الصيدلية.
        CheckConstraint(
            "status NOT IN ('REJECTED', 'SUSPENDED') OR "
            "(status_reason IS NOT NULL AND CHAR_LENGTH(TRIM(status_reason)) > 0)",
            name="chk_pharmacies_status_reason",
        ),
    )


class PharmacyStatusHistory(Base):
    """سجل إضافة فقط: حساب التشغيل يملك SELECT و INSERT لا غير (BR-026)."""

    __tablename__ = "pharmacy_status_history"

    id: Mapped[int] = id_column()
    pharmacy_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("pharmacies.id", name="fk_pharmacy_status_history_pharmacy", ondelete="RESTRICT"),
        nullable=False,
    )
    from_status: Mapped[str | None] = mapped_column(VARCHAR(24), nullable=True)
    to_status: Mapped[str] = mapped_column(VARCHAR(24), nullable=False)
    reason: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    actor_ref: Mapped[str | None] = ref_column(nullable=True)
    actor_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)

    __table_args__ = (
        Index("idx_pharmacy_status_history_pharmacy", "pharmacy_id", "id"),
        CheckConstraint(_in("to_status", PHARMACY_STATUSES), name="chk_pharmacy_status_history_to"),
        CheckConstraint(
            "from_status IS NULL OR " + _in("from_status", PHARMACY_STATUSES),
            name="chk_pharmacy_status_history_from",
        ),
        CheckConstraint(
            "actor_role IN ('PHARMACY', 'ADMIN', 'SYSTEM')", name="chk_pharmacy_status_history_actor"
        ),
        # السجل للإضافة فقط: صف بلا سبب لا يمكن تصحيحه لاحقًا، فيُمنع من البداية.
        CheckConstraint(
            "to_status NOT IN ('REJECTED', 'SUSPENDED') OR (reason IS NOT NULL AND CHAR_LENGTH(TRIM(reason)) > 0)",
            name="chk_pharmacy_status_history_reason",
        ),
    )


class Pharmacist(Base):
    __tablename__ = "pharmacists"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    pharmacy_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("pharmacies.id", name="fk_pharmacists_pharmacy", ondelete="RESTRICT"),
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(VARCHAR(120), nullable=False)
    license_number: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    phone: Mapped[str | None] = mapped_column(VARCHAR(16), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pharmacists_public_id"),
        # نفس الصيدلي قد يعمل في صيدليتين، فالتفرد داخل الصيدلية فقط.
        UniqueConstraint("pharmacy_id", "license_number", name="uq_pharmacists_pharmacy_license"),
        CheckConstraint("CHAR_LENGTH(TRIM(full_name)) > 0", name="chk_pharmacists_full_name"),
        CheckConstraint("CHAR_LENGTH(TRIM(license_number)) > 0", name="chk_pharmacists_license_number"),
    )


class PharmacyDocument(Base):
    """بيانات الوثيقة فقط؛ الملف نفسه على القرص في PHARMACY_UPLOAD_DIR."""

    __tablename__ = "pharmacy_documents"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    pharmacy_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("pharmacies.id", name="fk_pharmacy_documents_pharmacy", ondelete="RESTRICT"),
        nullable=False,
    )
    document_type: Mapped[str] = mapped_column(VARCHAR(32), nullable=False)
    original_filename: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    content_type: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64, charset="ascii", collation="ascii_bin"), nullable=False)
    storage_key: Mapped[str] = mapped_column(
        VARCHAR(80, charset="ascii", collation="ascii_bin"), nullable=False
    )
    uploaded_by_ref: Mapped[str] = ref_column()
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pharmacy_documents_public_id"),
        UniqueConstraint("storage_key", name="uq_pharmacy_documents_storage_key"),
        Index("idx_pharmacy_documents_pharmacy", "pharmacy_id", "created_at"),
        CheckConstraint(_in("document_type", DOCUMENT_TYPES), name="chk_pharmacy_documents_type"),
        CheckConstraint(
            _in("content_type", DOCUMENT_CONTENT_TYPES), name="chk_pharmacy_documents_content_type"
        ),
        CheckConstraint("size_bytes > 0", name="chk_pharmacy_documents_size"),
    )


# ======== المخزون (FR-INV-01..10)
# مخزون كل صيدلية وحركاته. كان خدمة مستقلة (inventory-service) ثم دُمج هنا [قرار المستخدم]:
# المخزون ملك الصيدلية ولا يُقرأ إلا معها.
#
# الكمية بالعلب (الوحدة التي تُباع)، والسعر للعلبة. `pharmacy_ref` هو public_id
# للصيدلية في الجدول pharmacies، و `medication_ref` مرجع منطقي لقاعدة الكتالوج بلا FK (BR-008).
#
# لماذا INT موقّع مع CHECK (quantity >= 0) لا UNSIGNED؟ في MySQL، طرح
# يعطي سالبًا على عمود UNSIGNED يرمي خطأ "out of range" بدل أن يُرفض
# بشرط WHERE، وسلوكه يتغير بالـ sql_mode. INT موقّع + CHECK يجعل القاعدة
# واضحة: الشرط في WHERE يمنع السالب منطقيًا، والـ CHECK يمنعه فيزيائيًا
# لو نسي أحد الشرط يومًا (BR-011).

INITIAL = "INITIAL"
RESTOCK = "RESTOCK"
ADJUSTMENT = "ADJUSTMENT"
DISPENSE = "DISPENSE"
DISPENSE_REVERSAL = "DISPENSE_REVERSAL"
MOVEMENT_TYPES = (INITIAL, RESTOCK, ADJUSTMENT, DISPENSE, DISPENSE_REVERSAL)


class InventoryItem(Base):
    __tablename__ = "pharmacy_inventory"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    pharmacy_ref: Mapped[str] = ref_column()
    medication_ref: Mapped[str] = ref_column()
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    unit_price: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    low_stock_threshold: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("5"))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pharmacy_inventory_public_id"),
        # سطر واحد لكل دواء في كل صيدلية (FR-INV-01).
        UniqueConstraint("pharmacy_ref", "medication_ref", name="uq_pharmacy_inventory_item"),
        # البحث عن توفر دواء يبدأ من الدواء ثم يرتب الصيدليات حسب المسافة.
        Index("idx_pharmacy_inventory_medication", "medication_ref", "is_available", "quantity"),
        CheckConstraint("quantity >= 0", name="chk_pharmacy_inventory_quantity"),
        CheckConstraint("unit_price >= 0", name="chk_pharmacy_inventory_unit_price"),
        CheckConstraint("low_stock_threshold >= 0", name="chk_pharmacy_inventory_threshold"),
    )


class StockMovement(Base):
    """سجل إضافة فقط لكل تغيير في الكمية (FR-INV-06/10، BR-026).

    `reference_ref` يربط حركات الصرف بعملية خصم واحدة (مفتاح الـ
    idempotency الذي ترسله order-service)، و `order_ref` بالطلب نفسه.
    القيد الفريد على (العنصر، النوع، المرجع) هو ما يجعل الخصم والتراجع
    عنه مرة واحدة فقط مهما تكرر الطلب أو تزامن.
    """

    __tablename__ = "stock_movements"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    inventory_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("pharmacy_inventory.id", name="fk_stock_movements_inventory", ondelete="RESTRICT"),
        nullable=False,
    )
    movement_type: Mapped[str] = mapped_column(VARCHAR(24), nullable=False)
    quantity_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_after: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str | None] = mapped_column(VARCHAR(255), nullable=True)
    reference_ref: Mapped[str | None] = ref_column(nullable=True)
    order_ref: Mapped[str | None] = ref_column(nullable=True)
    actor_ref: Mapped[str | None] = ref_column(nullable=True)
    actor_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_stock_movements_public_id"),
        UniqueConstraint(
            "inventory_id", "movement_type", "reference_ref", name="uq_stock_movements_reference"
        ),
        Index("idx_stock_movements_inventory", "inventory_id", "id"),
        Index("idx_stock_movements_type_created", "movement_type", "created_at"),
        Index("idx_stock_movements_reference", "reference_ref"),
        CheckConstraint(
            "movement_type IN ('INITIAL', 'RESTOCK', 'ADJUSTMENT', 'DISPENSE', 'DISPENSE_REVERSAL')",
            name="chk_stock_movements_type",
        ),
        CheckConstraint("quantity_delta <> 0", name="chk_stock_movements_delta"),
        CheckConstraint("quantity_after >= 0", name="chk_stock_movements_after"),
        # اتجاه الحركة يطابق نوعها: الصرف ينقص دائمًا، والتوريد يزيد دائمًا.
        CheckConstraint(
            "(movement_type IN ('INITIAL', 'RESTOCK', 'DISPENSE_REVERSAL') AND quantity_delta > 0) OR "
            "(movement_type = 'DISPENSE' AND quantity_delta < 0) OR movement_type = 'ADJUSTMENT'",
            name="chk_stock_movements_direction",
        ),
        CheckConstraint(
            "movement_type NOT IN ('DISPENSE', 'DISPENSE_REVERSAL') OR reference_ref IS NOT NULL",
            name="chk_stock_movements_dispense_reference",
        ),
        CheckConstraint(
            "actor_role IN ('PHARMACY', 'ADMIN', 'SYSTEM')", name="chk_stock_movements_actor"
        ),
    )
