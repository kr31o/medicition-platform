from __future__ import annotations

import logging

from sqlalchemy import and_, exists, func, literal_column, select
from sqlalchemy.orm import Session, aliased

from app import stock_deductions
from app.config import settings
from app.models import DISPENSE, DISPENSE_REVERSAL, StockMovement, database
from medplat.web import DependencyUnavailable
from medplat.internal import InternalClient

logger = logging.getLogger(__name__)


def _minutes(value: int):
    return literal_column(f"INTERVAL {int(value)} MINUTE")


def unreconciled_deductions(session: Session, *, after_id: int = 0, limit: int = 500) -> list[tuple[int, str]]:
    config = settings()
    reversal = aliased(StockMovement)
    now = func.utc_timestamp(6)
    first_id = func.min(StockMovement.id)
    rows = session.execute(
        select(first_id, StockMovement.reference_ref)
        .where(
            StockMovement.movement_type == DISPENSE,
            StockMovement.created_at < func.date_sub(now, _minutes(config.reconcile_min_age_minutes)),
            StockMovement.created_at >= func.date_sub(now, _minutes(config.reconcile_max_age_minutes)),
            ~exists().where(
                and_(
                    reversal.movement_type == DISPENSE_REVERSAL,
                    reversal.reference_ref == StockMovement.reference_ref,
                    reversal.inventory_id == StockMovement.inventory_id,
                )
            ),
        )
        .group_by(StockMovement.reference_ref)
        .having(first_id > after_id)
        .order_by(first_id)
        .limit(limit)
    ).all()
    return [(int(movement_id), ref) for movement_id, ref in rows if ref]


def reconcile_once() -> int:
    reversed_count = 0
    after_id = 0
    client = InternalClient("orders")
    while True:
        with database.transaction() as session:
            page = unreconciled_deductions(session, after_id=after_id)
        if not page:
            return reversed_count
        after_id = page[-1][0]
        refs = [ref for _, ref in page]
        try:
            response = client.post("/internal/v1/orders/deductions/status", json={"refs": refs})
        except DependencyUnavailable:
            logger.warning("orders-service unavailable; reconciliation postponed.")
            return reversed_count
        if not response.ok:
            logger.error("Deduction status check rejected: %s", response.body)
            return reversed_count
        states = response.data.get("items", {})
        for ref in refs:
            state = states.get(ref)
            if not state or state.get("committed") is not False or state.get("in_progress"):
                continue
            try:
                with database.transaction() as session:
                    result = stock_deductions.reverse(
                        session,
                        deduction_ref=ref,
                        reason="Reconciliation: the order was not dispensed",
                        actor={"ref": None, "role": "SYSTEM"},
                    )
            except Exception:
                logger.exception("Reconciliation failed for deduction %s", ref)
                continue
            if result["status"] == "REVERSED":
                reversed_count += 1
                logger.warning("Reversed orphan deduction %s", ref)
