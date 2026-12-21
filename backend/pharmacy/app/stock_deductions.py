from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import stock
from app.models import DISPENSE, DISPENSE_REVERSAL, InventoryItem, OutboxEvent, StockMovement
from medplat.db import is_duplicate_key
from medplat.events import record_event
from medplat.web import ApiError, Conflict


@dataclass(frozen=True, slots=True)
class DeductionLine:
    medication_ref: str
    quantity: int


def _existing(session: Session, deduction_ref: str) -> list[tuple[StockMovement, InventoryItem]]:
    return list(
        session.execute(
            select(StockMovement, InventoryItem)
            .join(InventoryItem, InventoryItem.id == StockMovement.inventory_id)
            .where(StockMovement.reference_ref == deduction_ref)
            .order_by(StockMovement.id)
        ).all()
    )


def _replay(session: Session, deduction_ref: str, pharmacy_ref: str, lines: list[DeductionLine]) -> dict[str, Any] | None:
    rows = _existing(session, deduction_ref)
    if not rows:
        return None
    dispensed = {item.medication_ref: -movement.quantity_delta for movement, item in rows if movement.movement_type == DISPENSE}
    same_request = (
        all(item.pharmacy_ref == pharmacy_ref for _, item in rows)
        and dispensed == {line.medication_ref: line.quantity for line in lines}
    )
    if not same_request:
        raise ApiError(
            "This deduction key was already used for a different request.",
            code="IDEMPOTENCY_KEY_REUSED",
            status=422,
        )
    if any(movement.movement_type == DISPENSE_REVERSAL for movement, _ in rows):
        raise Conflict("This deduction was already reversed.", code="DEDUCTION_REVERSED")
    return {
        "deduction_id": deduction_ref,
        "replayed": True,
        "items": [
            {"medication_id": item.medication_ref, "quantity": -movement.quantity_delta, "quantity_after": movement.quantity_after}
            for movement, item in rows
            if movement.movement_type == DISPENSE
        ],
    }


def deduct(
    session: Session,
    *,
    deduction_ref: str,
    pharmacy_ref: str,
    order_ref: str,
    owner_user_ref: str | None,
    lines: list[DeductionLine],
    actor: dict[str, str | None],
) -> dict[str, Any]:
    replay = _replay(session, deduction_ref, pharmacy_ref, lines)
    if replay is not None:
        return replay

    items = {
        row.medication_ref: row
        for row in session.scalars(
            select(InventoryItem).where(
                InventoryItem.pharmacy_ref == pharmacy_ref,
                InventoryItem.medication_ref.in_([line.medication_ref for line in lines]),
            )
        ).all()
    }
    missing = [line.medication_ref for line in lines if line.medication_ref not in items]
    if missing:
        raise stock.InsufficientStock(
            "Some items are not in this pharmacy's inventory.",
            details={ref: "not_stocked" for ref in missing},
        )

    ordered = sorted(lines, key=lambda line: items[line.medication_ref].id)
    results: list[dict[str, Any]] = []
    shortages: dict[str, str] = {}
    for line in ordered:
        item = items[line.medication_ref]
        after = stock.apply_quantity_change(session, item.id, -line.quantity)
        if after is None:
            shortages[line.medication_ref] = "insufficient"
            continue
        results.append({"item": item, "line": line, "after": after})

    if shortages:
        raise stock.InsufficientStock("Not enough stock to dispense this order.", details=shortages)

    for entry in results:
        item, line, after = entry["item"], entry["line"], entry["after"]
        session.add(
            StockMovement(
                inventory_id=item.id,
                movement_type=DISPENSE,
                quantity_delta=-line.quantity,
                quantity_after=after,
                reason="Order dispensed",
                reference_ref=deduction_ref,
                order_ref=order_ref,
                actor_ref=actor["ref"],
                actor_role=actor["role"],
            )
        )
    session.flush()

    for entry in results:
        item, line, after = entry["item"], entry["line"], entry["after"]
        stock.notify_low_stock(
            session, item, before=after + line.quantity, after=after, owner_user_ref=owner_user_ref, principal=None
        )
    record_event(
        session,
        OutboxEvent,
        event_type="StockDeducted",
        aggregate_type="DEDUCTION",
        aggregate_id=deduction_ref,
        payload={
            "deduction_ref": deduction_ref,
            "pharmacy_ref": pharmacy_ref,
            "order_ref": order_ref,
            "items": [
                {"medication_ref": e["line"].medication_ref, "quantity": e["line"].quantity, "quantity_after": e["after"]}
                for e in results
            ],
            "actor": actor,
        },
    )
    return {
        "deduction_id": deduction_ref,
        "replayed": False,
        "items": [
            {"medication_id": e["line"].medication_ref, "quantity": e["line"].quantity, "quantity_after": e["after"]}
            for e in sorted(results, key=lambda e: lines.index(e["line"]))
        ],
    }


def is_duplicate_deduction(exc: IntegrityError) -> bool:
    return is_duplicate_key(exc, "uq_stock_movements_reference")


def reverse(session: Session, *, deduction_ref: str, reason: str, actor: dict[str, str | None]) -> dict[str, Any]:
    rows = _existing(session, deduction_ref)
    dispensed = [(m, i) for m, i in rows if m.movement_type == DISPENSE]
    reversed_items = {i.id for m, i in rows if m.movement_type == DISPENSE_REVERSAL}
    if not dispensed:
        return {"deduction_id": deduction_ref, "status": "NOTHING_TO_REVERSE", "items": []}
    pending = sorted([(m, i) for m, i in dispensed if i.id not in reversed_items], key=lambda pair: pair[1].id)
    if not pending:
        return {"deduction_id": deduction_ref, "status": "ALREADY_REVERSED", "items": []}

    items = []
    for movement, item in pending:
        quantity = -movement.quantity_delta
        after = stock.apply_quantity_change(session, item.id, quantity, enforce_max=False)
        session.add(
            StockMovement(
                inventory_id=item.id,
                movement_type=DISPENSE_REVERSAL,
                quantity_delta=quantity,
                quantity_after=after,
                reason=reason[:255],
                reference_ref=deduction_ref,
                order_ref=movement.order_ref,
                actor_ref=actor["ref"],
                actor_role=actor["role"],
            )
        )
        items.append({"medication_id": item.medication_ref, "quantity": quantity, "quantity_after": after})
    session.flush()
    record_event(
        session,
        OutboxEvent,
        event_type="StockDeductionReversed",
        aggregate_type="DEDUCTION",
        aggregate_id=deduction_ref,
        payload={
            "deduction_ref": deduction_ref,
            "pharmacy_ref": pending[0][1].pharmacy_ref,
            "order_ref": pending[0][0].order_ref,
            "reason": reason,
            "items": items,
            "actor": actor,
        },
    )
    return {"deduction_id": deduction_ref, "status": "REVERSED", "items": items}
