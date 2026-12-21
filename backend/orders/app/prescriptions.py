from __future__ import annotations

import hashlib
import json
import logging
import unicodedata
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import FileStorage

from app import orders
from app.config import settings
from app.models import (
    database,
    IN_REVIEW,
    Order,
    OrderItem,
    OrderMissingItem,
    OrderPrescription,
    PENDING,
    PRESCRIPTION,
    QUOTED,
)
from app.order_placement import PlacementResult, _medications, _patient_name, _pharmacy, _quote
from medplat.db import is_duplicate_key
from medplat.security import Principal
from medplat.uploads import StoredFile, clean_filename, save_upload
from medplat.web import Conflict, NotFound

logger = logging.getLogger(__name__)


def file_path(storage_key: str) -> Path:
    return settings().prescription_dir / storage_key


def store(upload: FileStorage) -> StoredFile:
    return save_upload(
        upload,
        directory=settings().prescription_dir,
        limit=settings().prescription_max_bytes,
        invalid_type_message="Only JPEG, PNG or PDF files are accepted.",
    )


def remove_file(storage_key: str) -> None:
    try:
        file_path(storage_key).unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove prescription file %s", storage_key)


def _fingerprint(pharmacy_ref: str, sha256: str, note: str | None) -> str:
    canonical = json.dumps(
        {"kind": PRESCRIPTION, "pharmacy_id": pharmacy_ref, "file": sha256, "note": note or ""},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _check_open_limit(session, patient_user_ref: str) -> None:
    open_count = session.scalar(
        select(func.count())
        .select_from(Order)
        .where(Order.patient_user_ref == patient_user_ref, Order.kind == PRESCRIPTION, Order.status.in_((IN_REVIEW, QUOTED)))
    )
    if (open_count or 0) >= settings().max_open_prescriptions:
        raise Conflict(
            f"You already have {settings().max_open_prescriptions} prescriptions waiting. Wait for the pharmacies first.",
            code="TOO_MANY_OPEN_PRESCRIPTIONS",
        )


def submit(
    *,
    principal: Principal,
    idempotency_key: str,
    pharmacy_ref: str,
    note: str | None,
    upload: FileStorage,
) -> PlacementResult:
    with database.transaction() as session:
        existing = orders.find_by_key(session, principal.user_ref, idempotency_key)
    if existing is not None:
        stored = store(upload)
        remove_file(stored.storage_key)
        orders.ensure_same_request(existing, _fingerprint(pharmacy_ref, stored.sha256, note))
        return PlacementResult(existing, replayed=True)

    patient_name = _patient_name(principal)
    pharmacy = _pharmacy(pharmacy_ref)
    stored = store(upload)
    fingerprint = _fingerprint(pharmacy_ref, stored.sha256, note)
    try:
        with database.transaction() as session:
            _check_open_limit(session, principal.user_ref)
            order = orders.create_order(
                session,
                principal=principal,
                idempotency_key=idempotency_key,
                fingerprint=fingerprint,
                patient_name=patient_name,
                pharmacy=pharmacy,
                lines=[],
                note=note,
                currency=settings().currency,
                kind=PRESCRIPTION,
            )
            session.add(
                OrderPrescription(
                    order_id=order.id,
                    original_filename=clean_filename(upload.filename, fallback="prescription"),
                    content_type=stored.content_type,
                    size_bytes=stored.size_bytes,
                    sha256=stored.sha256,
                    storage_key=stored.storage_key,
                )
            )
            session.flush()
            session.refresh(order)
            return PlacementResult(order, replayed=False)
    except IntegrityError as exc:
        remove_file(stored.storage_key)
        if not is_duplicate_key(exc, "uq_orders_patient_idempotency"):
            raise
    except Exception:
        remove_file(stored.storage_key)
        raise
    with database.transaction() as session:
        existing = orders.find_by_key(session, principal.user_ref, idempotency_key)
        orders.ensure_same_request(existing, fingerprint)
        return PlacementResult(existing, replayed=True)


def prescription_file(order: Order) -> tuple[Path, OrderPrescription]:
    p = order.prescription
    if p is None:
        raise NotFound("This order has no prescription.", code="PRESCRIPTION_NOT_FOUND")
    path = file_path(p.storage_key)
    if not path.is_file():
        raise NotFound("The prescription file is missing.", code="PRESCRIPTION_FILE_MISSING")
    return path, p


def _state_conflict(order: Order, action: str) -> orders.OrderStateConflict:
    return orders.OrderStateConflict(
        f"Cannot {action} an order whose status is {order.status}.",
        details={"status": order.status, "action": action},
    )


def quote(
    *,
    order_public_id: str,
    pharmacy_ref: str,
    lines: list[tuple[str, int]],
    missing: list[str],
    principal: Principal,
) -> Order:
    with database.transaction() as session:
        order = orders.get_order_by_id(session, order_public_id, pharmacy_ref=pharmacy_ref)
        if order.status != IN_REVIEW:
            raise _state_conflict(order, "quote")
    medications = _medications(lines)
    quotes = _quote(pharmacy_ref, lines)

    with database.transaction() as session:
        order = orders.get_order_by_id(session, order_public_id, pharmacy_ref=pharmacy_ref, lock=True)
        if order.status != IN_REVIEW:
            raise _state_conflict(order, "quote")
        total = Decimal("0")
        for (ref, quantity), q in zip(lines, quotes):
            medication = medications[ref]
            unit_price = Decimal(q["unit_price"])
            line_total = unit_price * quantity
            total += line_total
            session.add(
                OrderItem(
                    order_id=order.id,
                    medication_ref=ref,
                    brand_name=medication["brand_name"],
                    generic_name=medication["generic_name"],
                    strength=medication["strength"],
                    dosage_form=medication["dosage_form"],
                    pack_size=Decimal(medication["pack_size"]),
                    pack_unit=medication["pack_unit"],
                    quantity=quantity,
                    unit_price_snapshot=unit_price,
                    line_total=line_total,
                )
            )
            order.currency = q["currency"]
        session.add_all([OrderMissingItem(order_id=order.id, name=name) for name in missing])
        order.total_amount = total
        order.status = QUOTED
        session.flush()
        session.refresh(order)
        orders.record_transition(session, order, from_status=IN_REVIEW, reason=None, principal=principal)
        return order


def approve(*, order_public_id: str, principal: Principal) -> Order:
    with database.transaction() as session:
        order = orders.get_order_by_id(session, order_public_id, patient_user_ref=principal.user_ref, lock=True)
        if order.status != QUOTED:
            raise _state_conflict(order, "approve")
        order.status = PENDING
        session.flush()
        orders.record_transition(
            session, order, from_status=QUOTED, reason=None, principal=principal, event_type="OrderQuoteApproved"
        )
        session.refresh(order)
        return order


def read_missing(fields, key: str = "missing") -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(fields.items(key, required=False, min_items=0, max_items=20)):
        if not isinstance(raw, str):
            fields.errors[f"{key}[{index}]"] = "Must be a string."
            continue
        name = " ".join(unicodedata.normalize("NFC", raw).split())
        if not 2 <= len(name) <= 150:
            fields.errors[f"{key}[{index}]"] = "Length must be between 2 and 150 characters."
        elif name.casefold() in seen:
            fields.errors[f"{key}[{index}]"] = "Duplicate name."
        else:
            seen.add(name.casefold())
            names.append(name)
    return names
