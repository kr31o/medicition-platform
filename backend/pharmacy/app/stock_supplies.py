from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import INITIAL, RESTOCK, StockMovement
from medplat.internal import InternalClient
from medplat.web import ApiError, DependencyUnavailable

logger = logging.getLogger(__name__)


class AdminStockShortage(ApiError):

    status, code = 409, "ADMIN_STOCK_SHORTAGE"


def _ask_supply(supply_ref: str, pharmacy_ref: str, pharmacy_name: str, lines: list[tuple[str, int]]) -> None:
    try:
        response = InternalClient("medication").post(
            "/internal/v1/stock/supplies",
            json={
                "pharmacy_id": pharmacy_ref,
                "pharmacy_name": pharmacy_name,
                "items": [{"medication_id": ref, "quantity": quantity} for ref, quantity in lines],
            },
            headers={"Idempotency-Key": supply_ref},
        )
    except DependencyUnavailable as exc:
        raise DependencyUnavailable("The administration stock could not be reached right now.") from exc
    if response.ok:
        return
    error = response.body.get("error") or {}
    if response.error_code == "ADMIN_STOCK_SHORTAGE":
        raise AdminStockShortage(
            "The administration stock is not enough for this quantity.",
            details=error.get("details") or {},
        )
    raise DependencyUnavailable("The administration stock could not be checked right now.")


def _settle_supply(supply_ref: str, *, saved: bool) -> None:
    path = f"/internal/v1/stock/supplies/{supply_ref}/" + ("confirm" if saved else "return")
    try:
        InternalClient("medication").post(path, json=None if saved else {"reason": "The pharmacy could not save this supply"})
    except DependencyUnavailable:
        logger.warning("Supply %s %s postponed: medication-service unavailable.", supply_ref, "confirmation" if saved else "return")


@contextmanager
def from_admin_stock(pharmacy_ref: str, pharmacy_name: str, lines: list[tuple[str, int]]) -> Iterator[str | None]:
    lines = [(ref, quantity) for ref, quantity in lines if quantity > 0]
    if not lines:
        yield None
        return
    supply_ref = str(uuid.uuid4())
    _ask_supply(supply_ref, pharmacy_ref, pharmacy_name, lines)
    try:
        yield supply_ref
    except BaseException:
        _settle_supply(supply_ref, saved=False)
        raise
    _settle_supply(supply_ref, saved=True)


def supplies_status(session: Session, refs: list[str]) -> dict[str, dict[str, bool]]:
    found = set(
        session.scalars(
            select(StockMovement.reference_ref).where(
                StockMovement.reference_ref.in_(refs), StockMovement.movement_type.in_((INITIAL, RESTOCK))
            )
        ).all()
    )
    return {ref: {"committed": ref in found} for ref in refs}
