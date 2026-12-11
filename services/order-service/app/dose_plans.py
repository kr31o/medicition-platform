"""[قرار المستخدم] طريقة الاستعمال كما يقترحها الصيدلي لكل صنف في الطلب.

الصيدلي يكتبها على صنف الطلب (order_items.dose_plan)، وعادةً في نافذة «قبول وصرف» نفسها
(set_plans ثم الصرف)، فتصل health-service مع حدث الصرف، أو بحدث OrderItemDosePlanned إن كتبها بعد
الصرف. [قرار المستخدم] هناك تصير جدول جرعات **فعّالًا فورًا** في «أدويتي»، يذكّر المريض بكل جرعة،
وهو يعدّله أو يوقفه متى شاء. المنصة نفسها لا تقترح جرعات: المواعيد من الصيدلي.

    {"days_of_week": [1..7], "times": [{"time": "08:00", "dose_amount": "1"}],
     "duration_days": 7 | null, "instructions": "بعد الأكل" | null}
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app import orders
from app.models import database, DISPENSED, Order, OrderItem, OutboxEvent
from medplat.events import record_event
from medplat.security import Principal, actor_of
from medplat.util import plain_decimal
from medplat.validation import Fields
from medplat.web import Conflict, NotFound


class DosePlanLocked(Conflict):
    code = "DOSE_PLAN_LOCKED"


def read(fields: Fields) -> dict[str, Any]:
    """يتحقق من الخطة ويرجعها بصيغة ثابتة (نفس حدود جدول الجرعات في health-service)."""
    days: list[int] = []
    for index, raw in enumerate(fields.items("days_of_week", max_items=7)):
        if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 7:
            fields.errors[f"days_of_week[{index}]"] = "Must be an integer from 1 (Monday) to 7 (Sunday)."
        elif raw in days:
            fields.errors[f"days_of_week[{index}]"] = "Duplicate day."
        else:
            days.append(raw)

    times: list[tuple[str, Decimal]] = []
    for index, raw in enumerate(fields.items("times", max_items=12)):
        child = fields.nested(f"times[{index}]", raw, allowed=("time", "dose_amount"))
        if child is None:
            continue
        at = child.time_of_day("time")
        amount = child.decimal("dose_amount", minimum=Decimal("0.01"), maximum=Decimal("1000"))
        fields.absorb(child)
        if at is None or amount is None:
            continue
        text = at.strftime("%H:%M")
        if any(text == t for t, _ in times):
            fields.errors[f"times[{index}].time"] = "Duplicate time."
        else:
            times.append((text, amount))

    duration = fields.integer("duration_days", required=False, minimum=1, maximum=365)
    instructions = fields.string("instructions", required=False, max_len=300)
    return {
        "days_of_week": sorted(days),
        "times": [{"time": t, "dose_amount": plain_decimal(a)} for t, a in sorted(times)],
        "duration_days": duration,
        "instructions": instructions,
    }


def _item(session, order: Order, item_public_id: str, *, lock: bool) -> OrderItem:
    statement = select(OrderItem).where(OrderItem.order_id == order.id, OrderItem.public_id == item_public_id)
    if lock:
        statement = statement.with_for_update()
    item = session.scalar(statement)
    if item is None:
        raise NotFound("Order item not found.", code="ORDER_ITEM_NOT_FOUND")
    return item


def set_plans(*, order_public_id: str, pharmacy_ref: str, plans: dict[str, dict[str, Any] | None]) -> None:
    """[قرار المستخدم] مواعيد عدة أصناف دفعة واحدة قبل الصرف مباشرة (نافذة «قبول وصرف»). None يمسح مواعيد الصنف."""
    if not plans:
        return
    with database.transaction() as session:
        order = orders.load(session, order_public_id, pharmacy_ref=pharmacy_ref, lock=True)
        if order.status not in orders.DOSE_PLAN_STATUSES or order.status == DISPENSED:
            raise DosePlanLocked("Dose plans can be sent with the dispense only while the order is pending.", details={"status": order.status})
        for item_public_id, plan in plans.items():
            _item(session, order, item_public_id, lock=True).dose_plan = plan


def set_plan(
    *, order_public_id: str, item_public_id: str, pharmacy_ref: str, plan: dict[str, Any] | None, principal: Principal
) -> Order:
    """يكتب الخطة (أو يحذفها بـ None). بعد الصرف: الكتابة تصل المريض اقتراحًا جديدًا، والحذف ممنوع
    لأن ما وصله صار في سجله ويقرر هو فيه."""
    with database.transaction() as session:
        order = orders.load(session, order_public_id, pharmacy_ref=pharmacy_ref, lock=True)
        if order.status not in orders.DOSE_PLAN_STATUSES:
            raise DosePlanLocked(
                "Dose plans can be set only on quoted, pending or dispensed orders.", details={"status": order.status}
            )
        item = _item(session, order, item_public_id, lock=True)
        if plan is None and order.status == DISPENSED:
            raise DosePlanLocked("This plan already reached the patient. Send a new one instead.")
        item.dose_plan = plan
        session.flush()
        if order.status == DISPENSED and plan is not None:
            record_event(
                session,
                OutboxEvent,
                event_type="OrderItemDosePlanned",
                aggregate_type="ORDER",
                aggregate_id=order.public_id,
                payload={
                    "order_ref": order.public_id,
                    "order_item_ref": item.public_id,
                    "patient_user_ref": order.patient_user_ref,
                    "pharmacy_ref": order.pharmacy_ref,
                    "pharmacy_name": order.pharmacy_name_snapshot,
                    "brand_name": item.brand_name,
                    "strength": item.strength,
                    "dose_plan": plan,
                    "actor": actor_of(principal),
                },
            )
        session.refresh(order)
        return order
