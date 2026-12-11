"""تحويل كل حدث إلى إشعار عربي: من يستلمه، وما نصه، وما أولويته (§13.2).

دوال صافية: تأخذ الحدث وترجع قائمة إشعارات (قد تكون فارغة). لا قاعدة
بيانات هنا، فتُختبر كل رسالة وحدها.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from medplat.util import count, money
from medplat.events import EventEnvelope


# مستلم خاص: كل حساب أدمن فعّال (inbox_handlers يسأل auth-service عنهم).
ADMINS = "*ADMINS*"


@dataclass(frozen=True, slots=True)
class Draft:
    recipient_user_ref: str
    type: str
    title: str
    message: str
    priority: str = "NORMAL"
    entity_type: str | None = None
    entity_ref: str | None = None




# ----------------------------------------------------------------------------- auth


def user_registered(env: EventEnvelope, _: Any) -> list[Draft]:
    p = env.payload
    if p.get("role") == "PHARMACY":
        text = "تم إنشاء حسابك. أكمل بيانات صيدليتك وارفع رخصتها لتُرسل للمراجعة."
    else:
        text = "تم إنشاء حسابك. أكمل ملفك الشخصي لتتمكن من طلب الأدوية."
    return [Draft(p["user_public_id"], "ACCOUNT_CREATED", "مرحبًا بك في المنصة", text)]


def account_status(env: EventEnvelope, _: Any) -> list[Draft]:
    """إيقاف الأدمن لحساب مريض وإعادة تفعيله. الموقوف لا يدخل، فيرى السبب في صفحة
    الدخول؛ الإشعار يبقى في سجله ويقرؤه حين يُعاد تفعيل حسابه."""
    p = env.payload
    if env.event_type == "UserSuspended":
        return [Draft(p["user_ref"], "ACCOUNT_SUSPENDED", "تم إيقاف حسابك", f"السبب: {p.get('reason')}. للاستفسار تواصل مع إدارة المنصة.", "HIGH")]
    return [Draft(p["user_ref"], "ACCOUNT_REACTIVATED", "أُعيد تفعيل حسابك", "يمكنك استعمال المنصة من جديد.", "NORMAL")]


# ----------------------------------------------------------------------------- orders

_ORDER_PATIENT = {
    "OrderDispensed": (
        "ORDER_DISPENSED",
        "قبلت الصيدلية طلبك وصرفته",
        "قبلت {pharmacy} طلبك وصرفته، وأُضيفت الأدوية إلى «أدويتي». إن كتب الصيدلي مواعيد الجرعات فسيصلك تذكير بكل جرعة.",
        "HIGH",
    ),
}


def order_event(env: EventEnvelope, _: Any) -> list[Draft]:
    p = env.payload
    pharmacy = p.get("pharmacy_name") or "الصيدلية"
    order_ref = p["order_ref"]
    prescription = p.get("kind") == "PRESCRIPTION"
    if env.event_type in _ORDER_PATIENT:
        kind, title, text, priority = _ORDER_PATIENT[env.event_type]
        text = text.format(pharmacy=pharmacy)
        planned = sum(1 for item in p.get("items") or [] if item.get("dose_plan"))
        # [قرار المستخدم] طريقة الاستعمال من الصيدلي تصل جدولًا مقترحًا لا يعمل حتى يفعّله المريض.
        if planned == 1:
            text += " وفي «أدويتي» جدول جرعات اقترحه الصيدلي: راجعه وفعّله."
        elif planned > 1:
            text += f" وفي «أدويتي» جداول جرعات اقترحها الصيدلي ({planned}): راجعها وفعّلها."
        return [Draft(p["patient_user_ref"], kind, title, text, priority, "ORDER", order_ref)]
    if env.event_type == "OrderRejected":
        reason = p.get("reason") or "لم يُذكر سبب"
        what = "وصفتك" if prescription else "طلبك"
        return [Draft(p["patient_user_ref"], "ORDER_REJECTED", f"تم رفض {what}", f"رفضت {pharmacy} {what}. السبب: {reason}", "HIGH", "ORDER", order_ref)]
    if env.event_type == "OrderCreated":
        if prescription:
            text = "وصلت صورة وصفة. افتحها، واختر أدويتها من مخزونك، وعلّم ما ليس عندك."
            return [Draft(p["pharmacy_owner_user_ref"], "NEW_PRESCRIPTION", "وصفة جديدة", text, "HIGH", "ORDER", order_ref)]
        text = f"وصل طلب جديد بقيمة {money(p.get('total_amount', '0'), p.get('currency', ''))} ({count(p.get('item_count', 0), 'item')})."
        return [Draft(p["pharmacy_owner_user_ref"], "NEW_ORDER", "طلب جديد", text, "HIGH", "ORDER", order_ref)]
    if env.event_type == "OrderQuoted":
        text = (
            f"اختارت {pharmacy} أدوية وصفتك بقيمة {money(p.get('total_amount', '0'), p.get('currency', ''))} "
            f"({count(p.get('item_count', 0), 'item')})"
        )
        if p.get("missing_count"):
            text += f"، وليس عندها {count(p['missing_count'], 'medication')} من الوصفة"
        text += ". راجع العرض ووافق عليه أو ارفضه."
        return [Draft(p["patient_user_ref"], "PRESCRIPTION_QUOTED", "عرض وصفتك جاهز", text, "HIGH", "ORDER", order_ref)]
    if env.event_type == "OrderQuoteApproved":
        text = "وافق المريض على عرض الوصفة. جهّز الأدوية واصرفها بـ «قبول وصرف»."
        return [Draft(p["pharmacy_owner_user_ref"], "PRESCRIPTION_APPROVED", "وافق المريض على العرض", text, "HIGH", "ORDER", order_ref)]
    if env.event_type == "OrderCancelled":
        if p.get("from_status") == "QUOTED":
            return [Draft(p["pharmacy_owner_user_ref"], "PRESCRIPTION_DECLINED", "رفض المريض عرض الوصفة",
                          "رفض المريض العرض الذي جهزته لوصفته.", "NORMAL", "ORDER", order_ref)]
        what = "وصفة" if prescription else "طلبًا"
        return [Draft(p["pharmacy_owner_user_ref"], "ORDER_CANCELLED", "أُلغي طلب", f"ألغى المريض {what} كان لدى صيدليتك.", "NORMAL", "ORDER", order_ref)]
    return []


def message_sent(env: EventEnvelope, _: Any) -> list[Draft]:
    """[قرار المستخدم] رسالة جديدة. الإشعارات غير المقروءة للمحادثة نفسها تُدمج في واحد (inbox_handlers)."""
    p = env.payload
    sender = p.get("sender_name") or ("الصيدلية" if p.get("sender_role") == "PHARMACY" else "المريض")
    preview = " ".join(str(p.get("preview") or "").split())
    return [Draft(p["recipient_user_ref"], "NEW_MESSAGE", f"رسالة من {sender}", preview or "رسالة جديدة", "NORMAL",
                  "CONVERSATION", p["conversation_ref"])]


# ----------------------------------------------------------------------------- pharmacy


def pharmacy_status(env: EventEnvelope, _: Any) -> list[Draft]:
    p = env.payload
    owner, ref, reason = p["owner_user_ref"], p["pharmacy_ref"], p.get("reason")
    action = p.get("action")
    if action == "approve":
        draft = Draft(owner, "PHARMACY_APPROVED", "تم اعتماد صيدليتك", "أصبحت صيدليتك ظاهرة للمرضى ويمكنك استقبال الطلبات.", "HIGH")
    elif action == "reject":
        draft = Draft(owner, "PHARMACY_REJECTED", "لم يُعتمد طلب صيدليتك", f"السبب: {reason}. يمكنك تعديل البيانات وإعادة التقديم.", "HIGH")
    elif action == "suspend":
        draft = Draft(owner, "PHARMACY_SUSPENDED", "تم إيقاف صيدليتك", f"السبب: {reason}. لن تظهر للمرضى حتى إعادة التفعيل.", "HIGH")
    elif action == "reinstate":
        draft = Draft(owner, "PHARMACY_REINSTATED", "أُعيد تفعيل صيدليتك", "صيدليتك ظاهرة للمرضى من جديد.", "NORMAL")
    else:
        # إعادة التقديم فعل صاحب الصيدلية نفسه؛ لا حاجة لإبلاغه بما فعله.
        return []
    return [Draft(draft.recipient_user_ref, draft.type, draft.title, draft.message, draft.priority, "PHARMACY", ref)]


# ----------------------------------------------------------------------------- المخزون (pharmacy)


def low_stock(env: EventEnvelope, medication_name: Callable[[str], str | None]) -> list[Draft]:
    p = env.payload
    if not p.get("owner_user_ref"):
        return []
    name = medication_name(p["medication_ref"]) or "أحد الأدوية"
    text = f"انخفض مخزون {name} إلى {count(p['quantity'], 'box', accusative=True)} (الحد الأدنى {p['threshold']})."
    return [Draft(p["owner_user_ref"], "LOW_STOCK", "مخزون منخفض", text, "HIGH", "INVENTORY_ITEM", p["inventory_ref"])]


# ----------------------------------------------------------------------------- health


def dose_due(env: EventEnvelope, _: Any) -> list[Draft]:
    p = env.payload
    text = f"{p['brand_name']} {p['strength']}: {count(p['dose_amount'], p.get('unit') or '')} — موعدها {p['local_time']}."
    if p.get("instructions"):
        text += f" ملاحظتك: {p['instructions']}"
    return [Draft(p["patient_user_ref"], "DOSE_DUE", "حان موعد جرعتك", text, "HIGH", "DOSE_TIME", p["dose_time_ref"])]


def schedule_proposed(env: EventEnvelope, _: Any) -> list[Draft]:
    """[قرار المستخدم] الصيدلي كتب مواعيد الجرعات بعد الصرف، فصارت جدولًا فعّالًا."""
    p = env.payload
    text = (
        f"كتبت {p.get('pharmacy_name') or 'الصيدلية'} مواعيد جرعات {p['brand_name']} {p['strength']}، "
        "وسيصلك تذكير بكل جرعة. يمكنك تعديلها أو إيقافها من «أدويتي»."
    )
    return [Draft(p["patient_user_ref"], "SCHEDULE_PROPOSED", "مواعيد جرعات من الصيدلية", text, "NORMAL",
                  "PATIENT_MEDICATION", p["patient_medication_ref"])]


def running_low(env: EventEnvelope, _: Any) -> list[Draft]:
    p = env.payload
    text = (
        f"بقي {count(p['quantity_on_hand'], p.get('unit') or '')} من {p['brand_name']} {p['strength']}. "
        "يمكنك طلب المزيد من صيدلية قريبة."
    )
    return [Draft(p["patient_user_ref"], "MEDICATION_RUNNING_LOW", "دواؤك على وشك النفاد", text, "HIGH",
                  "PATIENT_MEDICATION", p["patient_medication_ref"])]


# ----------------------------------------------------------------------------- medication (طلبات للإدارة)

_REQUEST_KIND = {"SHORTAGE": "دواء ناقص", "NEW_MEDICATION": "دواء جديد"}


def request_answered(env: EventEnvelope, _: Any) -> list[Draft]:
    """[قرار المستخدم] رد الأدمن على طلب مريض أو صيدلية."""
    p = env.payload
    about = f"{_REQUEST_KIND.get(p.get('request_type'), 'طلب')}: {p.get('subject') or 'دواء'}"
    reply = (p.get("admin_reply") or "").strip()
    if p.get("status") == "REJECTED":
        draft = ("MEDICATION_REQUEST_REJECTED", "رُفض طلبك للإدارة", f"رفضت الإدارة طلبك ({about}). السبب: {reply}", "HIGH")
    else:
        text = f"عالجت الإدارة طلبك ({about})." + (f" الرد: {reply}" if reply else "")
        draft = ("MEDICATION_REQUEST_RESOLVED", "تمت معالجة طلبك للإدارة", text, "NORMAL")
    kind, title, text, priority = draft
    return [Draft(p["requester_user_ref"], kind, title, text, priority, "MEDICATION_REQUEST", p["request_ref"])]


def admin_stock_low(env: EventEnvelope, _: Any) -> list[Draft]:
    """[قرار المستخدم] مخزون الإدارة من دواء نزل إلى حد التنبيه: لكل أدمن."""
    p = env.payload
    name = f"{p.get('brand_name') or 'أحد الأدوية'} {p.get('strength') or ''}".strip()
    if p["quantity"] == 0:
        text = f"نفد {name} من مخزون الإدارة. لن تستطيع الصيدليات إضافته حتى تزيد الكمية."
    else:
        text = f"انخفض مخزون الإدارة من {name} إلى {count(p['quantity'], 'box', accusative=True)} (حد التنبيه {p['threshold']})."
    return [Draft(ADMINS, "ADMIN_STOCK_LOW", "مخزون الإدارة منخفض", text, "HIGH", "MEDICATION", p["medication_ref"])]


BUILDERS: dict[str, Callable[[EventEnvelope, Any], list[Draft]]] = {
    "auth.UserRegistered": user_registered,
    "auth.UserSuspended": account_status,
    "auth.UserReactivated": account_status,
    "order.OrderCreated": order_event,
    "order.OrderRejected": order_event,
    "order.OrderDispensed": order_event,
    "order.OrderCancelled": order_event,
    "order.OrderQuoted": order_event,
    "order.OrderQuoteApproved": order_event,
    "order.MessageSent": message_sent,
    "pharmacy.PharmacyStatusChanged": pharmacy_status,
    "pharmacy.InventoryLowStock": low_stock,
    "health.DoseDue": dose_due,
    "health.MedicationRunningLow": running_low,
    "health.DoseScheduleProposed": schedule_proposed,
    "medication.MedicationRequestAnswered": request_answered,
    "medication.StockLow": admin_stock_low,
}
