"""المطابقة الدورية لخصومات الصرف مع order-service (سجل القرارات «ب»).

الخصم يحدث هنا (المخزون) ثم يُلتزم الطلب DISPENSED في order. إن انهارت
order-service بين الخطوتين يبقى خصم بلا طلب مصروف. هذه المهمة تبحث عن
خصومات عمرها بين 10 دقائق و24 ساعة لم يُتراجع عنها، وتسأل order-service عن
كل واحد: هل التزم طلبه؟ إن لم يلتزم تُعيد الكمية.

لماذا 10 دقائق؟ order-service لا تقبل تثبيت DISPENSED بمحاولة عمرها
أكثر من دقيقتين، فبعد 10 دقائق يستحيل أن يلتزم طلب لم يلتزم بعد —
المطابقة لا تسابق عملية صرف ما زالت جارية.
"""

from __future__ import annotations

import logging

from app import stock
from app.models import database
from medplat.web import DependencyUnavailable
from medplat.internal import InternalClient

logger = logging.getLogger(__name__)


def reconcile_once() -> int:
    """دورة مطابقة كاملة: كل الخصومات المرشحة، صفحة بعد صفحة، بسؤال جماعي."""
    reversed_count = 0
    after_id = 0
    client = InternalClient("order")
    while True:
        with database.transaction() as session:
            page = stock.unreconciled_deductions(session, after_id=after_id)
        if not page:
            return reversed_count
        after_id = page[-1][0]
        refs = [ref for _, ref in page]
        try:
            response = client.post("/internal/v1/orders/deductions/status", json={"refs": refs})
        except DependencyUnavailable:
            logger.warning("order-service unavailable; reconciliation postponed.")
            return reversed_count
        if not response.ok:
            logger.error("Deduction status check rejected: %s", response.body)
            return reversed_count
        states = response.data.get("items", {})
        for ref in refs:
            state = states.get(ref)
            if not state or state.get("committed") is not False or state.get("in_progress"):
                continue
            # خطأ في خصم واحد لا يوقف المطابقة لكل الخصومات الأخرى.
            try:
                with database.transaction() as session:
                    result = stock.reverse(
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
