"""منطق الطلبات: الإنشاء بـ idempotency، آلة الحالات، والعرض."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from app.models import OutboxEvent
from app.models import (
    CANCELLED,
    DISPENSED,
    IN_REVIEW,
    ORDER_STATUSES,
    PENDING,
    PRESCRIPTION,
    QUOTED,
    REJECTED,
    STANDARD,
    Order,
    OrderItem,
    OrderStatusHistory,
)
from medplat.web import ApiError, NotFound
from medplat.util import plain_decimal, utc_now
from medplat.events import record_event
from medplat.security import Principal, actor_of

# الإجراء → (الحالات المسموح الانتقال منها، الحالة الجديدة، الدور، هل السبب إلزامي).
# [قرار المستخدم] آلة §11.1 مبسّطة: الصيدلية تقبل الطلب فيُصرف فورًا (PENDING → DISPENSED، بروتوكوله
# الخاص في dispense.py)، أو ترفضه بسبب. بلا APPROVED ولا PREPARING ولا READY. المريض يلغي ما دام
# الطلب لم يُصرف. طلب الوصفة يمر قبلها بـ IN_REVIEW ثم QUOTED (prescriptions.py).
OPEN_STATUSES = (IN_REVIEW, QUOTED, PENDING)
TRANSITIONS: dict[str, tuple[tuple[str, ...], str, str, bool]] = {
    "reject": (OPEN_STATUSES, REJECTED, "PHARMACY", True),
    "cancel": (OPEN_STATUSES, CANCELLED, "PATIENT", False),
}

# الحدث لكل حالة جديدة. QUOTED → PENDING حدثه OrderQuoteApproved (يُمرَّر صراحة).
EVENT_FOR_STATUS = {
    IN_REVIEW: "OrderCreated",
    QUOTED: "OrderQuoted",
    PENDING: "OrderCreated",
    REJECTED: "OrderRejected",
    DISPENSED: "OrderDispensed",
    CANCELLED: "OrderCancelled",
}


class OrderStateConflict(ApiError):
    status, code = 409, "ORDER_STATE_CONFLICT"


def allowed_actions(order: Order, role: str) -> list[str]:
    actions = [
        action
        for action, (sources, _, owner, _) in TRANSITIONS.items()
        if owner == role and order.status in sources
    ]
    if role == "PHARMACY" and order.status == PENDING:
        actions.insert(0, "dispense")
    if role == "PHARMACY" and order.status == IN_REVIEW:
        actions.insert(0, "quote")
    if role == "PATIENT" and order.status == QUOTED:
        actions.insert(0, "approve")
    return actions


# الصيدلي يقترح طريقة الاستعمال ما دام الطلب لم يُرفض أو يُلغَ (وبعد الصرف أيضًا: تصل كجدول مقترح).
DOSE_PLAN_STATUSES = (QUOTED, PENDING, DISPENSED)


# ----------------------------------------------------------------------------- views


def item_view(item: OrderItem) -> dict[str, Any]:
    return {
        "dose_plan": item.dose_plan,
        "id": item.public_id,
        "medication_id": item.medication_ref,
        "brand_name": item.brand_name,
        "generic_name": item.generic_name,
        "strength": item.strength,
        "dosage_form": item.dosage_form,
        "pack_size": plain_decimal(item.pack_size),
        "pack_unit": item.pack_unit,
        "quantity": item.quantity,
        "unit_price": item.unit_price_snapshot,
        "line_total": item.line_total,
    }


def prescription_view(order: Order) -> dict[str, Any] | None:
    p = order.prescription
    if p is None:
        return None
    return {"original_filename": p.original_filename, "content_type": p.content_type, "size_bytes": p.size_bytes}


def order_view(order: Order, *, audience: str) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": order.public_id,
        "kind": order.kind,
        "status": order.status,
        "status_reason": order.status_reason,
        "total_amount": order.total_amount,
        "currency": order.currency,
        "patient_note": order.patient_note,
        "pharmacy": {"id": order.pharmacy_ref, "name": order.pharmacy_name_snapshot},
        "items": [item_view(item) for item in order.items],
        "missing_items": [m.name for m in order.missing_items],
        "created_at": order.created_at,
        "updated_at": order.updated_at,
        "dispensed_at": order.dispensed_at,
        "allowed_actions": allowed_actions(order, audience),
        # الوصفة للمريض والصيدلية وحدهما (لا واجهة طلبات للأدمن).
        "prescription": prescription_view(order),
    }
    if audience == "PHARMACY":
        view["patient"] = {"name": order.patient_name_snapshot}
        view["can_plan_doses"] = order.status in DOSE_PLAN_STATUSES
    return view


def history_view(row: OrderStatusHistory) -> dict[str, Any]:
    return {
        "from_status": row.from_status,
        "to_status": row.to_status,
        "reason": row.reason,
        "actor_role": row.actor_role,
        "changed_at": row.changed_at,
    }


def history(session: Session, order: Order) -> list[OrderStatusHistory]:
    return list(
        session.scalars(
            select(OrderStatusHistory).where(OrderStatusHistory.order_id == order.id).order_by(OrderStatusHistory.id)
        ).all()
    )


# ----------------------------------------------------------------------------- loading


def load(
    session: Session,
    public_id: str,
    *,
    patient_user_ref: str | None = None,
    pharmacy_ref: str | None = None,
    lock: bool = False,
) -> Order:
    """الطلب ضمن نطاق من يسأل فقط. طلب مريض آخر أو صيدلية أخرى = غير موجود."""
    statement = select(Order).where(Order.public_id == public_id)
    if patient_user_ref is not None:
        statement = statement.where(Order.patient_user_ref == patient_user_ref)
    if pharmacy_ref is not None:
        statement = statement.where(Order.pharmacy_ref == pharmacy_ref)
    if lock:
        statement = statement.with_for_update()
    order = session.scalar(statement)
    if order is None:
        raise NotFound("Order not found.", code="ORDER_NOT_FOUND")
    return order


def list_orders(
    session: Session,
    *,
    patient_user_ref: str | None = None,
    pharmacy_ref: str | None = None,
    statuses: tuple[str, ...] | None = None,
    limit: int,
    offset: int,
    oldest_first: bool = False,
) -> tuple[list[Order], int]:
    conditions = []
    if patient_user_ref is not None:
        conditions.append(Order.patient_user_ref == patient_user_ref)
    if pharmacy_ref is not None:
        conditions.append(Order.pharmacy_ref == pharmacy_ref)
    if statuses:
        conditions.append(Order.status.in_(statuses))
    total = session.scalar(select(func.count()).select_from(Order).where(*conditions)) or 0
    order_by = (Order.created_at, Order.id) if oldest_first else (Order.created_at.desc(), Order.id.desc())
    rows = session.scalars(select(Order).where(*conditions).order_by(*order_by).limit(limit).offset(offset)).all()
    return list(rows), int(total)


def status_counts(session: Session, *, pharmacy_ref: str | None = None) -> dict[str, int]:
    statement = select(Order.status, func.count()).group_by(Order.status)
    if pharmacy_ref is not None:
        statement = statement.where(Order.pharmacy_ref == pharmacy_ref)
    counts = dict.fromkeys(ORDER_STATUSES, 0)
    counts.update({status: int(n) for status, n in session.execute(statement).all()})
    return counts


# ----------------------------------------------------------------------------- idempotency


def request_hash(pharmacy_ref: str, lines: list[tuple[str, int]], note: str | None) -> str:
    """بصمة الطلب: نفس المفتاح بمحتوى مختلف يجب أن يُكشف لا أن يُعاد بصمت."""
    canonical = json.dumps(
        {"pharmacy_id": pharmacy_ref, "items": sorted(lines), "note": note or ""},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def find_by_key(session: Session, patient_user_ref: str, key: str) -> Order | None:
    return session.scalar(
        select(Order).where(Order.patient_user_ref == patient_user_ref, Order.idempotency_key == key)
    )


def ensure_same_request(order: Order, fingerprint: str) -> None:
    if order.request_hash != fingerprint:
        raise ApiError(
            "This Idempotency-Key was already used for a different order.",
            code="IDEMPOTENCY_KEY_REUSED",
            status=422,
        )


# ----------------------------------------------------------------------------- events & history


def event_payload(order: Order, *, from_status: str | None, principal: Principal | None) -> dict[str, Any]:
    return {
        "order_ref": order.public_id,
        "kind": order.kind,
        "patient_user_ref": order.patient_user_ref,
        "pharmacy_ref": order.pharmacy_ref,
        "pharmacy_owner_user_ref": order.pharmacy_owner_user_ref,
        "pharmacy_name": order.pharmacy_name_snapshot,
        "status": order.status,
        "from_status": from_status,
        "reason": order.status_reason,
        "total_amount": order.total_amount,
        "currency": order.currency,
        "item_count": len(order.items),
        "missing_count": len(order.missing_items),
        "actor": actor_of(principal),
    }


def record_transition(
    session: Session,
    order: Order,
    *,
    from_status: str | None,
    reason: str | None,
    principal: Principal | None,
    extra_payload: dict[str, Any] | None = None,
    event_type: str | None = None,
) -> None:
    now = utc_now()
    actor = actor_of(principal)
    session.add(
        OrderStatusHistory(
            order_id=order.id,
            from_status=from_status,
            to_status=order.status,
            reason=reason,
            actor_ref=actor["ref"],
            actor_role=actor["role"],
            changed_at=now,
        )
    )
    record_event(
        session,
        OutboxEvent,
        event_type=event_type or EVENT_FOR_STATUS[order.status],
        aggregate_type="ORDER",
        aggregate_id=order.public_id,
        payload={**event_payload(order, from_status=from_status, principal=principal), **(extra_payload or {})},
        occurred_at=now,
    )


def create(
    session: Session,
    *,
    principal: Principal,
    idempotency_key: str,
    fingerprint: str,
    patient_name: str,
    pharmacy: dict[str, Any],
    lines: list[dict[str, Any]],
    note: str | None,
    currency: str,
    kind: str = STANDARD,
) -> Order:
    total = sum((line["line_total"] for line in lines), Decimal("0"))
    order = Order(
        kind=kind,
        status=IN_REVIEW if kind == PRESCRIPTION else PENDING,
        patient_user_ref=principal.user_ref,
        patient_name_snapshot=patient_name,
        pharmacy_ref=pharmacy["id"],
        pharmacy_owner_user_ref=pharmacy["owner_user_ref"],
        pharmacy_name_snapshot=pharmacy["name"],
        total_amount=total,
        currency=currency,
        patient_note=note,
        idempotency_key=idempotency_key,
        request_hash=fingerprint,
    )
    order.items = [OrderItem(**line) for line in lines]
    session.add(order)
    session.flush()
    record_transition(session, order, from_status=None, reason=None, principal=principal)
    return order


def transition(session: Session, order: Order, *, action: str, reason: str | None, principal: Principal) -> Order:
    """انتقال عادي على صف مقفول بـ FOR UPDATE (FR-ORD-04، BR-014)."""
    sources, target, _, _ = TRANSITIONS[action]
    if order.status not in sources:
        raise OrderStateConflict(
            f"Cannot {action} an order whose status is {order.status}.",
            details={"status": order.status, "action": action},
        )
    from_status = order.status
    order.status = target
    if target in (REJECTED, CANCELLED):
        order.status_reason = reason
    session.flush()
    record_transition(session, order, from_status=from_status, reason=reason, principal=principal)
    return order


def committed_deductions(session: Session, refs: list[str], attempt_ttl_seconds: int) -> dict[str, dict[str, bool]]:
    """نسخة جماعية للمطابقة: حالة مئات الخصومات باستعلامين بدل مئات الطلبات."""
    if not refs:
        return {}
    committed = set(
        session.scalars(select(Order.deduction_ref).where(Order.deduction_ref.in_(refs), Order.status == DISPENSED)).all()
    )
    in_progress = set(
        session.scalars(
            select(Order.dispense_attempt_ref).where(
                Order.dispense_attempt_ref.in_(refs),
                Order.dispense_attempt_at > func.date_sub(func.utc_timestamp(6), _seconds(attempt_ttl_seconds)),
            )
        ).all()
    )
    return {ref: {"committed": ref in committed, "in_progress": ref in in_progress} for ref in refs}


def committed_deduction(session: Session, deduction_ref: str, attempt_ttl_seconds: int) -> dict[str, bool]:
    """للمطابقة في pharmacy-service: هل التزم طلب بهذا الخصم؟"""
    committed = session.scalar(
        select(func.count()).select_from(Order).where(Order.deduction_ref == deduction_ref, Order.status == DISPENSED)
    )
    in_progress = session.scalar(
        select(func.count())
        .select_from(Order)
        .where(
            Order.dispense_attempt_ref == deduction_ref,
            Order.dispense_attempt_at > func.date_sub(func.utc_timestamp(6), _seconds(attempt_ttl_seconds)),
        )
    )
    return {"committed": bool(committed), "in_progress": bool(in_progress)}


def _seconds(value: int):
    return literal_column(f"INTERVAL {int(value)} SECOND")
