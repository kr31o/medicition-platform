from __future__ import annotations

import logging
from uuid import uuid4

from sqlalchemy import func, literal_column, or_, select, update

from app import orders
from app.config import settings
from app.models import database, DISPENSED, Order, PENDING
from medplat.web import ApiError, Conflict, DependencyUnavailable
from medplat.internal import InternalClient
from medplat.security import Principal

logger = logging.getLogger(__name__)


class AttemptLost(Exception):
    pass


def _release(order_id: int, attempt_ref: str) -> None:
    try:
        with database.transaction() as session:
            session.execute(
                update(Order)
                .where(Order.id == order_id, Order.dispense_attempt_ref == attempt_ref)
                .values(dispense_attempt_ref=None, dispense_attempt_at=None)
                .execution_options(synchronize_session=False)
            )
    except Exception:
        logger.exception("Could not release dispense attempt %s", attempt_ref)


def _compensate(attempt_ref: str, reason: str) -> None:
    try:
        response = InternalClient("pharmacy").post(
            f"/internal/v1/deductions/{attempt_ref}/reverse", json={"reason": reason}
        )
        if not response.ok:
            logger.error("Reversal of %s rejected: %s", attempt_ref, response.body)
    except DependencyUnavailable:
        logger.error("Reversal of %s failed; stock reconciliation in pharmacy-service will restore it.", attempt_ref)


def dispense(*, order_public_id: str, pharmacy_ref: str, principal: Principal) -> Order:
    ttl = settings().dispense_attempt_ttl_seconds
    attempt_ref = str(uuid4())

    with database.transaction() as session:
        order = orders.get_order_by_id(session, order_public_id, pharmacy_ref=pharmacy_ref, lock=True)
        if order.status != PENDING:
            raise orders.OrderStateConflict(
                f"Cannot dispense an order whose status is {order.status}.",
                details={"status": order.status, "action": "dispense"},
            )
        claimed = session.execute(
            update(Order)
            .where(
                Order.id == order.id,
                or_(Order.dispense_attempt_ref.is_(None), Order.dispense_attempt_at <= _ttl_ago(ttl)),
            )
            .values(dispense_attempt_ref=attempt_ref, dispense_attempt_at=func.utc_timestamp(6))
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            raise Conflict("This order is already being dispensed.", code="DISPENSE_IN_PROGRESS")
        order_id = order.id
        lines = [{"medication_id": item.medication_ref, "quantity": item.quantity} for item in order.items]
        owner_user_ref = order.pharmacy_owner_user_ref

    try:
        response = InternalClient("pharmacy").post(
            "/internal/v1/deductions",
            json={
                "pharmacy_id": pharmacy_ref,
                "order_id": order_public_id,
                "owner_user_ref": owner_user_ref,
                "actor_ref": principal.user_ref,
                "items": lines,
            },
            headers={"Idempotency-Key": attempt_ref},
        )
    except DependencyUnavailable:
        _compensate(attempt_ref, "Inventory call failed during dispense")
        _release(order_id, attempt_ref)
        raise

    if response.status == 409 and response.error_code == "INSUFFICIENT_STOCK":
        _release(order_id, attempt_ref)
        raise ApiError(
            "Not enough stock to dispense this order.",
            code="INSUFFICIENT_STOCK",
            status=409,
            details=(response.body.get("error") or {}).get("details") or {},
        )
    if not response.ok:
        _release(order_id, attempt_ref)
        raise DependencyUnavailable("Stock could not be deducted.")

    try:
        with database.transaction() as session:
            result = session.execute(
                update(Order)
                .where(
                    Order.id == order_id,
                    Order.status == PENDING,
                    Order.dispense_attempt_ref == attempt_ref,
                    Order.dispense_attempt_at > _ttl_ago(ttl),
                )
                .values(
                    status=DISPENSED,
                    deduction_ref=attempt_ref,
                    dispensed_at=func.utc_timestamp(6),
                    dispense_attempt_ref=None,
                    dispense_attempt_at=None,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                raise AttemptLost()
            order = orders.get_order_by_id(session, order_public_id, pharmacy_ref=pharmacy_ref)
            session.refresh(order)
            orders.record_transition(
                session,
                order,
                from_status=PENDING,
                reason=None,
                principal=principal,
                extra_payload={
                    "deduction_ref": attempt_ref,
                    "dispensed_at": order.dispensed_at,

                    "items": [
                        {
                            "order_item_ref": item.public_id,
                            "medication_ref": item.medication_ref,
                            "brand_name": item.brand_name,
                            "generic_name": item.generic_name,
                            "strength": item.strength,
                            "dosage_form": item.dosage_form,
                            "pack_size": item.pack_size,
                            "pack_unit": item.pack_unit,
                            "quantity": item.quantity,
                            "dose_plan": item.dose_plan,
                        }
                        for item in order.items
                    ],
                },
            )
    except AttemptLost:
        _compensate(attempt_ref, "Dispense attempt expired before commit")
        _release(order_id, attempt_ref)
        raise Conflict("The dispense attempt expired. Please try again.", code="DISPENSE_ATTEMPT_EXPIRED")
    except Exception:
        state = _committed_state(order_id, attempt_ref)
        if state == "COMMITTED":
            with database.transaction() as session:
                return orders.get_order_by_id(session, order_public_id, pharmacy_ref=pharmacy_ref)
        if state == "NOT_COMMITTED":
            _compensate(attempt_ref, "Order transaction failed during dispense")
            _release(order_id, attempt_ref)
        raise
    return order


def _ttl_ago(ttl: int):
    return func.date_sub(func.utc_timestamp(6), literal_column(f"INTERVAL {int(ttl)} SECOND"))


def _committed_state(order_id: int, attempt_ref: str) -> str:
    try:
        with database.transaction() as session:
            row = session.execute(
                select(Order.status, Order.deduction_ref).where(Order.id == order_id).with_for_update()
            ).first()
    except Exception:
        logger.exception("Could not verify dispense %s; leaving it to reconciliation.", attempt_ref)
        return "UNKNOWN"
    if row is not None and row.status == DISPENSED and row.deduction_ref == attempt_ref:
        return "COMMITTED"
    return "NOT_COMMITTED"
