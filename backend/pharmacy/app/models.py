from __future__ import annotations

from datetime import datetime, time
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, Computed, ForeignKey, Index, Integer, text, UniqueConstraint
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, DECIMAL, INTEGER, TIME, TINYINT, VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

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


database = Database(database_settings("PHARMACY"))
OutboxEvent = define_outbox_model(Base, "pharmacy")


PENDING_APPROVAL = "PENDING_APPROVAL"
ACTIVE = "ACTIVE"
REJECTED = "REJECTED"
SUSPENDED = "SUSPENDED"
PHARMACY_STATUSES = (PENDING_APPROVAL, ACTIVE, REJECTED, SUSPENDED)

DOCUMENT_TYPES = ("PHARMACY_LICENSE", "COMMERCIAL_REGISTRATION", "PHARMACIST_LICENSE", "OTHER")
DOCUMENT_CONTENT_TYPES = ("application/pdf", "image/png", "image/jpeg")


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
    owner_user_ref: Mapped[str] = ref_column("owner_user_public_id", key="owner_user_ref")
    name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    license_number: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
    license_key: Mapped[str | None] = mapped_column(
        VARCHAR(64), Computed("IF(status = 'REJECTED', NULL, license_number)", persisted=True), nullable=True
    )
    phone: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    city: Mapped[str] = mapped_column(VARCHAR(100), nullable=False)
    address_line: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    latitude: Mapped[Decimal] = mapped_column(DECIMAL(9, 6), nullable=False)
    longitude: Mapped[Decimal] = mapped_column(DECIMAL(9, 6), nullable=False)
    opens_at: Mapped[time | None] = mapped_column(TIME, nullable=True)
    closes_at: Mapped[time | None] = mapped_column(TIME, nullable=True)
    open_24h: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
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
        UniqueConstraint("owner_user_ref", name="uq_pharmacies_owner_user_ref"),
        UniqueConstraint("license_key", name="uq_pharmacies_license_key"),
        Index("idx_pharmacies_status_location", "status", "latitude", "longitude"),
        Index("idx_pharmacies_status_created", "status", "created_at"),
        CheckConstraint(allowed_values_sql("status", PHARMACY_STATUSES), name="chk_pharmacies_status"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="chk_pharmacies_latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="chk_pharmacies_longitude"),
        CheckConstraint("CHAR_LENGTH(TRIM(name)) > 0", name="chk_pharmacies_name"),
        CheckConstraint("CHAR_LENGTH(TRIM(license_number)) > 0", name="chk_pharmacies_license_number"),
        CheckConstraint("closed_days < 127", name="chk_pharmacies_closed_days"),
        CheckConstraint(
            "(open_24h = 1 AND opens_at IS NULL AND closes_at IS NULL) OR "
            "(open_24h = 0 AND ((opens_at IS NULL AND closes_at IS NULL) OR "
            "(opens_at IS NOT NULL AND closes_at IS NOT NULL AND opens_at <> closes_at)))",
            name="chk_pharmacies_hours",
        ),
        CheckConstraint(
            "status NOT IN ('REJECTED', 'SUSPENDED') OR "
            "(status_reason IS NOT NULL AND CHAR_LENGTH(TRIM(status_reason)) > 0)",
            name="chk_pharmacies_status_reason",
        ),
    )


class PharmacyStatusHistory(Base):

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
    actor_ref: Mapped[str | None] = ref_column("actor_user_public_id", key="actor_ref", nullable=True)
    actor_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)

    __table_args__ = (
        Index("idx_pharmacy_status_history_pharmacy", "pharmacy_id", "id"),
        CheckConstraint(allowed_values_sql("to_status", PHARMACY_STATUSES), name="chk_pharmacy_status_history_to"),
        CheckConstraint(
            "from_status IS NULL OR " + allowed_values_sql("from_status", PHARMACY_STATUSES),
            name="chk_pharmacy_status_history_from",
        ),
        CheckConstraint(
            "actor_role IN ('PHARMACY', 'ADMIN', 'SYSTEM')", name="chk_pharmacy_status_history_actor"
        ),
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
        UniqueConstraint("pharmacy_id", "license_number", name="uq_pharmacists_pharmacy_license"),
        CheckConstraint("CHAR_LENGTH(TRIM(full_name)) > 0", name="chk_pharmacists_full_name"),
        CheckConstraint("CHAR_LENGTH(TRIM(license_number)) > 0", name="chk_pharmacists_license_number"),
    )


class PharmacyDocument(Base):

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
    uploaded_by_ref: Mapped[str] = ref_column("uploaded_by_user_public_id", key="uploaded_by_ref")
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pharmacy_documents_public_id"),
        UniqueConstraint("storage_key", name="uq_pharmacy_documents_storage_key"),
        Index("idx_pharmacy_documents_pharmacy", "pharmacy_id", "created_at"),
        CheckConstraint(allowed_values_sql("document_type", DOCUMENT_TYPES), name="chk_pharmacy_documents_type"),
        CheckConstraint(
            allowed_values_sql("content_type", DOCUMENT_CONTENT_TYPES), name="chk_pharmacy_documents_content_type"
        ),
        CheckConstraint("size_bytes > 0", name="chk_pharmacy_documents_size"),
    )


INITIAL = "INITIAL"
RESTOCK = "RESTOCK"
ADJUSTMENT = "ADJUSTMENT"
DISPENSE = "DISPENSE"
DISPENSE_REVERSAL = "DISPENSE_REVERSAL"


class InventoryItem(Base):
    __tablename__ = "pharmacy_inventory"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    pharmacy_ref: Mapped[str] = ref_column("pharmacy_public_id", key="pharmacy_ref")
    medication_ref: Mapped[str] = ref_column("medication_public_id", key="medication_ref")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    unit_price: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    low_stock_threshold: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("5"))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_pharmacy_inventory_public_id"),

        UniqueConstraint("pharmacy_ref", "medication_ref", name="uq_pharmacy_inventory_item"),
        Index("idx_pharmacy_inventory_medication", "medication_ref", "is_available", "quantity"),
        CheckConstraint("quantity >= 0", name="chk_pharmacy_inventory_quantity"),
        CheckConstraint("unit_price >= 0", name="chk_pharmacy_inventory_unit_price"),
        CheckConstraint("low_stock_threshold >= 0", name="chk_pharmacy_inventory_threshold"),
    )


class StockMovement(Base):

    __tablename__ = "stock_movements"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    inventory_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("pharmacy_inventory.id", name="fk_stock_movements_inventory", ondelete="RESTRICT"),
        nullable=False,
    )
    movement_type: Mapped[str] = mapped_column(VARCHAR(24), nullable=False)
    quantity_delta: Mapped[int] = mapped_column("quantity_change", Integer, nullable=False, key="quantity_delta")
    quantity_after: Mapped[int] = mapped_column("quantity_after_change", Integer, nullable=False, key="quantity_after")
    reason: Mapped[str | None] = mapped_column(VARCHAR(255), nullable=True)
    reference_ref: Mapped[str | None] = ref_column("movement_reference_id", key="reference_ref", nullable=True)
    order_ref: Mapped[str | None] = ref_column("order_public_id", key="order_ref", nullable=True)
    actor_ref: Mapped[str | None] = ref_column("actor_user_public_id", key="actor_ref", nullable=True)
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
        CheckConstraint("quantity_change <> 0", name="chk_stock_movements_delta"),
        CheckConstraint("quantity_after_change >= 0", name="chk_stock_movements_after"),
        CheckConstraint(
            "(movement_type IN ('INITIAL', 'RESTOCK', 'DISPENSE_REVERSAL') AND quantity_change > 0) OR "
            "(movement_type = 'DISPENSE' AND quantity_change < 0) OR movement_type = 'ADJUSTMENT'",
            name="chk_stock_movements_direction",
        ),
        CheckConstraint(
            "movement_type NOT IN ('DISPENSE', 'DISPENSE_REVERSAL') OR movement_reference_id IS NOT NULL",
            name="chk_stock_movements_dispense_reference",
        ),
        CheckConstraint(
            "actor_role IN ('PHARMACY', 'ADMIN', 'SYSTEM')", name="chk_stock_movements_actor"
        ),
    )
