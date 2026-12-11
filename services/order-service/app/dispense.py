"""بروتوكول الصرف PENDING → DISPENSED: قبول الصيدلية هو الصرف (§11.2، FR-ORD-13، BR-012، سجل القرارات «ب» و«د»).

المواصفة ترسم الخصم والصرف داخل transaction واحدة، وهذا مستحيل حرفيًا
لأن المخزون والطلب في قاعدتين منفصلتين (database-per-service). البديل
المعتمد ثلاث مراحل:

1. **الحجز:** على صف الطلب المقفول نتحقق أنه PENDING ونسجل محاولة صرف
   بمعرّف جديد. طلبا صرف متزامنان: الثاني يجد محاولة حية فيُرفض، فلا
   يُخصم المخزون مرتين.
2. **الخصم:** المخزون (في pharmacy-service) يُخصم ذريًا بهذا المعرّف كمفتاح idempotency.
3. **الالتزام:** UPDATE مشروط يجعل الطلب DISPENSED فقط إن كانت محاولتنا
   ما زالت هي المحاولة الحية وعمرها أقل من دقيقتين.

أي فشل بعد الخصم يُعوَّض فورًا بالتراجع عنه. وإن تعذّر التعويض نفسه
(انقطاع، انهيار العملية) فمهمة المطابقة في pharmacy-service تجد الخصم اليتيم
بعد 10 دقائق وتعيده. النتيجة: لا طلب DISPENSED بلا خصم، ولا خصم يبقى
بلا طلب DISPENSED.
"""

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
    """محاولتنا لم تعد الحية (انتهت مدتها) — يجب التراجع عن الخصم."""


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
        # المحاولة تنتهي وحدها بعد دقيقتين؛ الفشل هنا يؤخر إعادة المحاولة فقط.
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

    # 1) الحجز — بساعة قاعدة البيانات لا ساعة التطبيق: نفس الساعة التي
    # يقيس بها الالتزام (المرحلة 3) والمطابقة في pharmacy-service عمر المحاولة. لو
    # انحرفت ساعة الخادم عن MySQL لانهار ضمان "لا التزام بعد دقيقتين".
    with database.transaction() as session:
        order = orders.load(session, order_public_id, pharmacy_ref=pharmacy_ref, lock=True)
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

    # 2) الخصم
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
        # لا نعرف إن تم الخصم أم لا (قد يكون انقطع الرد فقط): نتراجع احتياطًا.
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

    # 3) الالتزام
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
            order = orders.load(session, order_public_id, pharmacy_ref=pharmacy_ref)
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
                    # Health يبني سجل المريض من هذه اللقطات (UC-HLT-01) دون أن يسأل أحدًا.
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
                            # [قرار المستخدم] طريقة الاستعمال من الصيدلي: تصير جدولًا مقترحًا في «أدويتي».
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
        # فشل غامض: قد يكون الـ COMMIT وصل MySQL ثم انقطع الرد. التعويض الأعمى
        # هنا قد يعيد مخزون طلب صُرف فعلًا. نتحقق
        # أولًا؛ وإن تعذّر التحقق نترك القرار للمطابقة في pharmacy-service، فهي تسأل
        # order-service نفسها قبل أي تراجع.
        state = _committed_state(order_id, attempt_ref)
        if state == "COMMITTED":
            with database.transaction() as session:
                return orders.load(session, order_public_id, pharmacy_ref=pharmacy_ref)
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
            # قراءة مقفولة لا عادية: تحت REPEATABLE READ تنتظر الـ COMMIT الذي
            # ربما ما زال في الطريق، فترى آخر نسخة ملتزمة. القراءة العادية قد ترى
            # PENDING بينما الالتزام على وشك الوصول، فنعيد مخزون طلب صُرف فعلًا.
            row = session.execute(
                select(Order.status, Order.deduction_ref).where(Order.id == order_id).with_for_update()
            ).first()
    except Exception:
        logger.exception("Could not verify dispense %s; leaving it to reconciliation.", attempt_ref)
        return "UNKNOWN"
    if row is not None and row.status == DISPENSED and row.deduction_ref == attempt_ref:
        return "COMMITTED"
    return "NOT_COMMITTED"
