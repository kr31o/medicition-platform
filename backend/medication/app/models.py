from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, event, ForeignKey, Index, text, UniqueConstraint
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DECIMAL, INTEGER, VARCHAR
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
    utc_datetime,
)
from medplat.events import define_outbox_model

from app.composition import composition_key


class Base(DeclarativeBase):
    pass


database = Database(database_settings("MEDICATION"))
OutboxEvent = define_outbox_model(Base, "medication")


DOSAGE_FORMS = (
    "TABLET",
    "CAPSULE",
    "SYRUP",
    "SUSPENSION",
    "INJECTION",
    "CREAM",
    "OINTMENT",
    "GEL",
    "DROPS",
    "INHALER",
    "SUPPOSITORY",
    "PATCH",
    "SACHET",
    "OTHER",
)

CATEGORIES = (
    "ANALGESIC",
    "ANTIBIOTIC",
    "CARDIOVASCULAR",
    "DIABETES",
    "RESPIRATORY",
    "GASTROINTESTINAL",
    "ALLERGY",
    "VITAMINS",
    "DERMATOLOGY",
    "NEUROLOGY",
    "HORMONAL",
    "EYE_ENT",
    "MUSCULOSKELETAL",
    "OTHER",
)

PACK_UNITS = ("TABLET", "CAPSULE", "ML", "G", "DOSE", "PIECE")


class Medication(Base):
    __tablename__ = "medications"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    brand_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    generic_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    strength: Mapped[str] = mapped_column(VARCHAR(50), nullable=False)
    dosage_form: Mapped[str] = mapped_column(VARCHAR(24), nullable=False)
    category: Mapped[str] = mapped_column(VARCHAR(24), nullable=False, server_default=text("'OTHER'"))
    manufacturer: Mapped[str | None] = mapped_column(VARCHAR(120), nullable=True)
    pack_size: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    pack_unit: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    description: Mapped[str | None] = mapped_column(VARCHAR(2000), nullable=True)
    composition_key: Mapped[str] = mapped_column(CHAR(40, charset="ascii", collation="ascii_bin"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    stock_quantity: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text("'5000'"))
    low_stock_threshold: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text("'500'"))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_medications_public_id"),
        UniqueConstraint("brand_name", "strength", "dosage_form", name="uq_medications_identity"),
        Index("idx_medications_active_brand", "is_active", "brand_name"),
        Index("idx_medications_active_generic", "is_active", "generic_name"),
        Index("idx_medications_active_category", "is_active", "category"),
        Index("idx_medications_active_composition", "is_active", "composition_key"),
        CheckConstraint(allowed_values_sql("dosage_form", DOSAGE_FORMS), name="chk_medications_dosage_form"),
        CheckConstraint(allowed_values_sql("category", CATEGORIES), name="chk_medications_category"),
        CheckConstraint(allowed_values_sql("pack_unit", PACK_UNITS), name="chk_medications_pack_unit"),
        CheckConstraint("pack_size > 0", name="chk_medications_pack_size"),
        CheckConstraint("CHAR_LENGTH(TRIM(brand_name)) > 0", name="chk_medications_brand_name"),
        CheckConstraint("CHAR_LENGTH(TRIM(generic_name)) > 0", name="chk_medications_generic_name"),
        CheckConstraint("CHAR_LENGTH(TRIM(strength)) > 0", name="chk_medications_strength"),
    )


REQUEST_TYPES = ("SHORTAGE", "NEW_MEDICATION")
REQUEST_STATUSES = ("OPEN", "RESOLVED", "REJECTED")
REQUESTER_ROLES = ("PATIENT", "PHARMACY")


class MedicationRequest(Base):

    __tablename__ = "medication_requests"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    request_type: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    requester_user_ref: Mapped[str] = ref_column("requester_user_public_id", key="requester_user_ref")
    requester_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    requester_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    medication_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("medications.id", name="fk_medication_requests_medication", ondelete="RESTRICT"),
        nullable=True,
    )
    medication_name: Mapped[str | None] = mapped_column(VARCHAR(150), nullable=True)
    details: Mapped[str | None] = mapped_column(VARCHAR(300), nullable=True)
    note: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'OPEN'"))
    admin_reply: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    answered_by_ref: Mapped[str | None] = ref_column("answered_by_user_public_id", key="answered_by_ref", nullable=True)
    answered_at: Mapped[datetime | None] = utc_datetime()
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_medication_requests_public_id"),
        Index("idx_medication_requests_requester", "requester_user_ref", "id"),
        Index("idx_medication_requests_status", "status", "id"),
        CheckConstraint(allowed_values_sql("status", REQUEST_STATUSES), name="chk_medication_requests_status"),
        CheckConstraint(allowed_values_sql("requester_role", REQUESTER_ROLES), name="chk_medication_requests_role"),
        CheckConstraint(
            "(request_type = 'SHORTAGE' AND medication_id IS NOT NULL AND medication_name IS NULL) OR "
            "(request_type = 'NEW_MEDICATION' AND medication_id IS NULL AND medication_name IS NOT NULL "
            "AND CHAR_LENGTH(TRIM(medication_name)) > 0)",
            name="chk_medication_requests_subject",
        ),
        CheckConstraint(
            "(status = 'OPEN' AND answered_at IS NULL AND answered_by_user_public_id IS NULL) OR "
            "(status <> 'OPEN' AND answered_at IS NOT NULL AND answered_by_user_public_id IS NOT NULL)",
            name="chk_medication_requests_answer",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR (admin_reply IS NOT NULL AND CHAR_LENGTH(TRIM(admin_reply)) > 0)",
            name="chk_medication_requests_reject_reason",
        ),
    )


STOCK_MOVEMENT_TYPES = ("RESTOCK", "WITHDRAWAL", "COUNT", "SUPPLY", "SUPPLY_RETURN")
SUPPLY_STATUSES = ("PENDING", "CONFIRMED", "RETURNED")


class StockSupply(Base):

    __tablename__ = "stock_supplies"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    pharmacy_ref: Mapped[str] = ref_column("pharmacy_public_id", key="pharmacy_ref")
    pharmacy_name: Mapped[str] = mapped_column(VARCHAR(150), nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(16), nullable=False, server_default=text("'PENDING'"))
    created_at: Mapped[datetime] = created_at_column()
    settled_at: Mapped[datetime | None] = utc_datetime()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_stock_supplies_public_id"),
        Index("idx_stock_supplies_status", "status", "created_at"),
        CheckConstraint(allowed_values_sql("status", SUPPLY_STATUSES), name="chk_stock_supplies_status"),
        CheckConstraint("(status = 'PENDING') = (settled_at IS NULL)", name="chk_stock_supplies_settled"),
    )


class StockMovement(Base):

    __tablename__ = "stock_movements"

    id: Mapped[int] = id_column()
    public_id: Mapped[str] = public_id_column()
    medication_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("medications.id", name="fk_stock_movements_medication", ondelete="RESTRICT"),
        nullable=False,
    )
    movement_type: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    quantity_delta: Mapped[int] = mapped_column("quantity_change", INTEGER(), nullable=False, key="quantity_delta")
    quantity_after: Mapped[int] = mapped_column("quantity_after_change", INTEGER(unsigned=True), nullable=False, key="quantity_after")
    supply_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("stock_supplies.id", name="fk_stock_movements_supply", ondelete="RESTRICT"),
        nullable=True,
    )
    note: Mapped[str | None] = mapped_column(VARCHAR(255), nullable=True)
    actor_ref: Mapped[str | None] = ref_column("actor_user_public_id", key="actor_ref", nullable=True)
    actor_role: Mapped[str] = mapped_column(VARCHAR(16), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("public_id", name="uq_stock_movements_public_id"),
        UniqueConstraint("supply_id", "medication_id", "movement_type", name="uq_stock_movements_supply"),
        Index("idx_stock_movements_medication", "medication_id", "id"),
        CheckConstraint(allowed_values_sql("movement_type", STOCK_MOVEMENT_TYPES), name="chk_stock_movements_type"),
        CheckConstraint("quantity_change <> 0", name="chk_stock_movements_delta"),
        CheckConstraint(
            "(movement_type IN ('SUPPLY', 'SUPPLY_RETURN')) = (supply_id IS NOT NULL)",
            name="chk_stock_movements_supply_link",
        ),
    )


@event.listens_for(Medication, "before_insert")
@event.listens_for(Medication, "before_update")
def _set_composition_key(_mapper, _connection, medication: Medication) -> None:
    medication.composition_key = composition_key(
        medication.generic_name, medication.strength, medication.dosage_form, medication.brand_name
    )
