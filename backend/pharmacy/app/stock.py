from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import INITIAL, InventoryItem, OutboxEvent, StockMovement
from medplat.db import is_duplicate_key
from medplat.events import record_event
from medplat.security import Principal, actor_of
from medplat.web import ApiError, Conflict, NotFound

MAX_QUANTITY = 1_000_000


class InsufficientStock(ApiError):
    status, code = 409, "INSUFFICIENT_STOCK"


def item_view(item: InventoryItem, medications: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": item.public_id,
        "medication_id": item.medication_ref,
        "medication": medications.get(item.medication_ref),
        "quantity": item.quantity,
        "unit_price": item.unit_price,
        "currency": settings().currency,
        "is_available": item.is_available,
        "low_stock_threshold": item.low_stock_threshold,
        "is_low_stock": item.quantity <= item.low_stock_threshold,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def movement_view(movement: StockMovement) -> dict[str, Any]:
    return {
        "id": movement.public_id,
        "movement_type": movement.movement_type,
        "quantity_delta": movement.quantity_delta,
        "quantity_after": movement.quantity_after,
        "reason": movement.reason,
        "order_id": movement.order_ref,
        "actor_role": movement.actor_role,
        "created_at": movement.created_at,
    }


def get_inventory_item(session: Session, pharmacy_ref: str, public_id: str, *, lock: bool = False) -> InventoryItem:
    statement = select(InventoryItem).where(
        InventoryItem.pharmacy_ref == pharmacy_ref, InventoryItem.public_id == public_id
    )
    if lock:
        statement = statement.with_for_update()
    item = session.scalar(statement)
    if item is None:
        raise NotFound("Inventory item not found.", code="INVENTORY_ITEM_NOT_FOUND")
    return item


def list_inventory_items(
    session: Session,
    pharmacy_ref: str,
    *,
    medication_refs: list[str] | None,
    low_stock: bool,
    limit: int,
    offset: int,
) -> tuple[list[InventoryItem], int]:
    conditions = [InventoryItem.pharmacy_ref == pharmacy_ref]
    if medication_refs is not None:
        if not medication_refs:
            return [], 0
        conditions.append(InventoryItem.medication_ref.in_(medication_refs))
    if low_stock:
        conditions.append(InventoryItem.quantity <= InventoryItem.low_stock_threshold)
    total = session.scalar(select(func.count()).select_from(InventoryItem).where(*conditions)) or 0
    rows = session.scalars(
        select(InventoryItem)
        .where(*conditions)
        .order_by((InventoryItem.quantity <= InventoryItem.low_stock_threshold).desc(), InventoryItem.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), int(total)


def apply_quantity_change(session: Session, item_id: int, delta: int, *, enforce_max: bool = True) -> int | None:
    statement = update(InventoryItem).where(InventoryItem.id == item_id)
    if delta < 0:
        statement = statement.where(InventoryItem.quantity >= -delta).values(
            quantity=InventoryItem.quantity - (-delta)
        )
    else:
        if enforce_max:
            statement = statement.where(InventoryItem.quantity + delta <= MAX_QUANTITY)
        statement = statement.values(quantity=InventoryItem.quantity + delta)
    result = session.execute(statement.execution_options(synchronize_session=False))
    if result.rowcount == 0:
        return None
    return int(session.scalar(select(InventoryItem.quantity).where(InventoryItem.id == item_id)))


def notify_low_stock(
    session: Session,
    item: InventoryItem,
    *,
    before: int | None,
    after: int,
    owner_user_ref: str | None,
    principal: Principal | None,
    before_threshold: int | None = None,
) -> None:
    threshold = item.low_stock_threshold
    was_low = before is not None and before <= (threshold if before_threshold is None else before_threshold)
    if not was_low and after <= threshold:
        record_event(
            session,
            OutboxEvent,
            event_type="InventoryLowStock",
            aggregate_type="INVENTORY_ITEM",
            aggregate_id=item.public_id,
            payload={
                "inventory_ref": item.public_id,
                "pharmacy_ref": item.pharmacy_ref,
                "owner_user_ref": owner_user_ref,
                "medication_ref": item.medication_ref,
                "quantity": after,
                "threshold": threshold,
                "actor": actor_of(principal),
            },
        )


def create_inventory_item(
    session: Session,
    *,
    pharmacy_ref: str,
    values: dict[str, Any],
    principal: Principal,
    supply_ref: str | None = None,
) -> InventoryItem:
    quantity = values["quantity"]
    item = InventoryItem(pharmacy_ref=pharmacy_ref, **values)
    session.add(item)
    try:
        session.flush()
    except IntegrityError as exc:
        if is_duplicate_key(exc, "uq_pharmacy_inventory_item"):
            raise Conflict(
                "This medication is already in your inventory. Use a restock movement instead.",
                code="INVENTORY_ITEM_EXISTS",
            ) from exc
        raise
    actor = actor_of(principal)
    if quantity > 0:
        session.add(
            StockMovement(
                inventory_id=item.id,
                movement_type=INITIAL,
                quantity_delta=quantity,
                quantity_after=quantity,
                reason="Initial stock",
                reference_ref=supply_ref,
                actor_ref=actor["ref"],
                actor_role=actor["role"],
            )
        )
    notify_low_stock(
        session, item, before=None, after=quantity, owner_user_ref=principal.user_ref, principal=principal
    )
    record_event(
        session,
        OutboxEvent,
        event_type="InventoryItemCreated",
        aggregate_type="INVENTORY_ITEM",
        aggregate_id=item.public_id,
        payload={
            "inventory_ref": item.public_id,
            "pharmacy_ref": pharmacy_ref,
            "medication_ref": item.medication_ref,
            "quantity": quantity,
            "unit_price": item.unit_price,
            "actor": actor,
        },
    )
    return item


def update_inventory_item(
    session: Session, *, pharmacy_ref: str, public_id: str, changes: dict[str, Any], principal: Principal
) -> InventoryItem:
    item = get_inventory_item(session, pharmacy_ref, public_id, lock=True)
    before = {key: getattr(item, key) for key in changes}
    changed = [key for key, value in changes.items() if before[key] != value]
    for key in changed:
        setattr(item, key, changes[key])
    if changed:
        session.flush()
        record_event(
            session,
            OutboxEvent,
            event_type="InventoryItemUpdated",
            aggregate_type="INVENTORY_ITEM",
            aggregate_id=item.public_id,
            payload={
                "inventory_ref": item.public_id,
                "pharmacy_ref": pharmacy_ref,
                "medication_ref": item.medication_ref,
                "changes": {key: {"from": before[key], "to": changes[key]} for key in changed},
                "actor": actor_of(principal),
            },
        )
        if "low_stock_threshold" in changed:
            notify_low_stock(
                session,
                item,
                before=item.quantity,
                after=item.quantity,
                owner_user_ref=principal.user_ref,
                principal=principal,
                before_threshold=before["low_stock_threshold"],
            )
    return item


def record_movement(
    session: Session,
    *,
    pharmacy_ref: str,
    public_id: str,
    movement_type: str,
    delta: int,
    principal: Principal,
    supply_ref: str | None = None,
) -> tuple[InventoryItem, StockMovement]:
    item = get_inventory_item(session, pharmacy_ref, public_id)
    after = apply_quantity_change(session, item.id, delta)
    if after is None and delta < 0:
        raise InsufficientStock(
            "The adjustment would make the stock negative.",
            details={"quantity": item.quantity, "requested_delta": delta},
        )
    if after is None:
        raise Conflict(f"Stock cannot exceed {MAX_QUANTITY} units.", code="QUANTITY_LIMIT")
    actor = actor_of(principal)
    movement = StockMovement(
        inventory_id=item.id,
        movement_type=movement_type,
        quantity_delta=delta,
        quantity_after=after,
        reference_ref=supply_ref,
        actor_ref=actor["ref"],
        actor_role=actor["role"],
    )
    session.add(movement)
    session.flush()
    session.refresh(item)
    record_event(
        session,
        OutboxEvent,
        event_type="StockAdjusted",
        aggregate_type="INVENTORY_ITEM",
        aggregate_id=item.public_id,
        payload={
            "inventory_ref": item.public_id,
            "pharmacy_ref": pharmacy_ref,
            "medication_ref": item.medication_ref,
            "movement_type": movement_type,
            "quantity_delta": delta,
            "quantity_after": after,
            "actor": actor,
        },
    )
    notify_low_stock(
        session, item, before=after - delta, after=after, owner_user_ref=principal.user_ref, principal=principal
    )
    return item, movement


def movements_for(session: Session, item: InventoryItem, *, limit: int, offset: int) -> tuple[list[StockMovement], int]:
    total = session.scalar(
        select(func.count()).select_from(StockMovement).where(StockMovement.inventory_id == item.id)
    )
    rows = session.scalars(
        select(StockMovement)
        .where(StockMovement.inventory_id == item.id)
        .order_by(StockMovement.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), int(total or 0)
