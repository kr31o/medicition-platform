"""[قرار المستخدم] الرسائل بين المريض والصيدلية.

محادثتان من نوعين:
- **عامة**: واحدة لكل مريض وصيدلية، يفتحها المريض من صفحة الصيدلية («راسل الصيدلية»). الصيدلية
  لا تبدأ محادثة عامة: لا تعرف المرضى إلا من طلباتهم.
- **محادثة طلب**: واحدة لكل طلب، يفتحها أي من الطرفين من صفحة الطلب.

لماذا في order-service؟ الطرفان هما طرفا الطلب نفساهما، ومحادثة الطلب مربوطة به بمفتاح أجنبي داخل
القاعدة نفسها (BR-008: لا مفاتيح بين قاعدتين).

الرسائل إضافة فقط: لا تعديل ولا حذف (MySQL نفسها ترفضهما، setup.py). لكل طرف «آخر رسالة قرأها»،
فغير المقروء = رسائل الطرف الآخر بعدها. كل رسالة تُنشر حدثًا (MessageSent) يصير إشعارًا في الجرس.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, literal_column, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import orders
from app.models import Conversation, database, Message, Order, OutboxEvent
from app.placement import _patient_name
from medplat.db import is_duplicate_key
from medplat.events import record_event
from medplat.internal import InternalClient
from medplat.security import Principal, actor_of, resolve_pharmacy_tenant
from medplat.web import ApiError, NotFound, RateLimited

PAGE = 50
# رسائل الطرف الواحد في الدقيقة داخل محادثة واحدة: يكفي أي حديث حقيقي ويمنع الإغراق.
MAX_PER_MINUTE = 20


class PharmacyNotAvailable(ApiError):
    status, code = 422, "PHARMACY_NOT_AVAILABLE"


# ----------------------------------------------------------------------------- النطاق


class Scope:
    """من يسأل: المريض بحسابه، والصيدلية بصيدليتها (من الـ token، BR-010)."""

    def __init__(self, principal: Principal, *, require_active: bool = False) -> None:
        self.principal = principal
        self.role = principal.role
        if self.role == "PHARMACY":
            tenant = resolve_pharmacy_tenant(principal, require_active=require_active)
            self.pharmacy_ref = tenant.pharmacy_ref
            self.condition = Conversation.pharmacy_ref == tenant.pharmacy_ref
            self.read_column = Conversation.pharmacy_last_read_id
        else:
            self.pharmacy_ref = None
            self.condition = Conversation.patient_user_ref == principal.user_ref
            self.read_column = Conversation.patient_last_read_id

    def last_read(self, conversation: Conversation) -> int | None:
        return conversation.pharmacy_last_read_id if self.role == "PHARMACY" else conversation.patient_last_read_id

    def set_last_read(self, conversation: Conversation, message_id: int) -> None:
        if self.role == "PHARMACY":
            conversation.pharmacy_last_read_id = max(conversation.pharmacy_last_read_id or 0, message_id)
        else:
            conversation.patient_last_read_id = max(conversation.patient_last_read_id or 0, message_id)


# ----------------------------------------------------------------------------- العرض


def message_view(message: Message, role: str) -> dict[str, Any]:
    return {
        "id": message.public_id,
        "body": message.body,
        "sender_role": message.sender_role,
        "mine": message.sender_role == role,
        "created_at": message.created_at,
    }


def conversation_view(
    conversation: Conversation, scope: Scope, *, order: Order | None, unread: int, last: Message | None
) -> dict[str, Any]:
    return {
        "id": conversation.public_id,
        "pharmacy": {"id": conversation.pharmacy_ref, "name": conversation.pharmacy_name_snapshot},
        "patient": {"name": conversation.patient_name_snapshot},
        "order": (
            {"id": order.public_id, "kind": order.kind, "status": order.status, "created_at": order.created_at}
            if order is not None
            else None
        ),
        "last_message": message_view(last, scope.role) if last is not None else None,
        "last_message_at": conversation.last_message_at,
        "unread": unread,
        "created_at": conversation.created_at,
    }


def _unread_counts(session: Session, scope: Scope, ids: list[int]) -> dict[int, int]:
    if not ids:
        return {}
    rows = session.execute(
        select(Message.conversation_id, func.count())
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.conversation_id.in_(ids),
            Message.sender_role != scope.role,
            Message.id > func.coalesce(scope.read_column, 0),
        )
        .group_by(Message.conversation_id)
    ).all()
    return {conversation_id: int(n) for conversation_id, n in rows}


def _last_messages(session: Session, ids: list[int]) -> dict[int, Message]:
    if not ids:
        return {}
    latest = (
        select(func.max(Message.id).label("id")).where(Message.conversation_id.in_(ids)).group_by(Message.conversation_id)
    ).subquery()
    rows = session.scalars(select(Message).join(latest, latest.c.id == Message.id)).all()
    return {m.conversation_id: m for m in rows}


def _orders(session: Session, conversations: list[Conversation]) -> dict[int, Order]:
    ids = [c.order_id for c in conversations if c.order_id]
    if not ids:
        return {}
    return {o.id: o for o in session.scalars(select(Order).where(Order.id.in_(ids))).all()}


def _views(session: Session, scope: Scope, conversations: list[Conversation]) -> list[dict[str, Any]]:
    ids = [c.id for c in conversations]
    unread, last, linked = _unread_counts(session, scope, ids), _last_messages(session, ids), _orders(session, conversations)
    return [
        conversation_view(c, scope, order=linked.get(c.order_id), unread=unread.get(c.id, 0), last=last.get(c.id))
        for c in conversations
    ]


# ----------------------------------------------------------------------------- القوائم


def list_for(principal: Principal, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
    """محادثات فيها رسائل، الأحدث أولًا."""
    scope = Scope(principal)
    conditions = [scope.condition, Conversation.last_message_at.is_not(None)]
    with database.transaction() as session:
        total = session.scalar(select(func.count()).select_from(Conversation).where(*conditions)) or 0
        rows = list(
            session.scalars(
                select(Conversation)
                .where(*conditions)
                .order_by(Conversation.last_message_at.desc(), Conversation.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return _views(session, scope, rows), int(total)


def unread_total(principal: Principal) -> int:
    scope = Scope(principal)
    with database.transaction() as session:
        return int(
            session.scalar(
                select(func.count())
                .select_from(Message)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(scope.condition, Message.sender_role != scope.role, Message.id > func.coalesce(scope.read_column, 0))
            )
            or 0
        )


# ----------------------------------------------------------------------------- الفتح


def load(session: Session, scope: Scope, public_id: str, *, lock: bool = False) -> Conversation:
    statement = select(Conversation).where(Conversation.public_id == public_id, scope.condition)
    if lock:
        statement = statement.with_for_update()
    conversation = session.scalar(statement)
    if conversation is None:
        raise NotFound("Conversation not found.", code="CONVERSATION_NOT_FOUND")
    return conversation


def _get_or_create(values: dict[str, Any], scope: Scope) -> tuple[dict[str, Any], bool]:
    key = (
        Conversation.patient_user_ref == values["patient_user_ref"],
        Conversation.pharmacy_ref == values["pharmacy_ref"],
        Conversation.thread_key == (values.get("order_id") or 0),
    )
    for attempt in (1, 2):
        with database.transaction() as session:
            existing = session.scalar(select(Conversation).where(*key))
            if existing is not None:
                return _views(session, scope, [existing])[0], False
            try:
                conversation = Conversation(**values)
                session.add(conversation)
                session.flush()
                session.refresh(conversation)
                return _views(session, scope, [conversation])[0], True
            except IntegrityError as exc:
                # أُنشئت للتو من تبويب آخر: المحاولة الثانية تجدها.
                if attempt == 2 or not is_duplicate_key(exc, "uq_conversations_thread"):
                    raise
    raise RuntimeError("unreachable")  # pragma: no cover


def open_general(principal: Principal, pharmacy_ref: str) -> tuple[dict[str, Any], bool]:
    """المريض يراسل صيدلية معتمدة (محادثة عامة واحدة لهما)."""
    scope = Scope(principal)
    response = InternalClient("pharmacy").post("/internal/v1/pharmacies/lookup", json={"ids": [pharmacy_ref]})
    items = response.data.get("items", []) if response.ok else []
    pharmacy = items[0] if items else None
    if pharmacy is None or pharmacy["status"] != "ACTIVE":
        raise PharmacyNotAvailable("This pharmacy is not available.", details={"pharmacy_id": "Pharmacy is not available."})
    values = {
        "patient_user_ref": principal.user_ref,
        "patient_name_snapshot": _patient_name(principal),
        "pharmacy_ref": pharmacy["id"],
        "pharmacy_owner_user_ref": pharmacy["owner_user_ref"],
        "pharmacy_name_snapshot": pharmacy["name"],
    }
    return _get_or_create(values, scope)


def open_for_order(principal: Principal, order_public_id: str) -> tuple[dict[str, Any], bool]:
    """محادثة طلب، لصاحبه أو للصيدلية المرسل إليها."""
    scope = Scope(principal)
    with database.transaction() as session:
        if scope.role == "PHARMACY":
            order = orders.load(session, order_public_id, pharmacy_ref=scope.pharmacy_ref)
        else:
            order = orders.load(session, order_public_id, patient_user_ref=principal.user_ref)
        values = {
            "patient_user_ref": order.patient_user_ref,
            "patient_name_snapshot": order.patient_name_snapshot,
            "pharmacy_ref": order.pharmacy_ref,
            "pharmacy_owner_user_ref": order.pharmacy_owner_user_ref,
            "pharmacy_name_snapshot": order.pharmacy_name_snapshot,
            "order_id": order.id,
        }
    return _get_or_create(values, scope)


# ----------------------------------------------------------------------------- الرسائل


def thread(
    principal: Principal, public_id: str, *, after: str | None = None, before: str | None = None
) -> dict[str, Any]:
    """رسائل محادثة بترتيبها: آخر 50 (افتراضيًا)، أو ما بعد رسالة (للتحديث)، أو ما قبلها (الأقدم)."""
    scope = Scope(principal)
    with database.transaction() as session:
        conversation = load(session, scope, public_id)

        def anchor(message_public_id: str) -> int:
            found = session.scalar(
                select(Message.id).where(Message.conversation_id == conversation.id, Message.public_id == message_public_id)
            )
            if found is None:
                raise NotFound("Message not found.", code="MESSAGE_NOT_FOUND")
            return found

        base = select(Message).where(Message.conversation_id == conversation.id)
        has_more = False
        if after:
            rows = list(session.scalars(base.where(Message.id > anchor(after)).order_by(Message.id).limit(200)).all())
        else:
            if before:
                base = base.where(Message.id < anchor(before))
            newest = list(session.scalars(base.order_by(Message.id.desc()).limit(PAGE + 1)).all())
            has_more = len(newest) > PAGE
            rows = list(reversed(newest[:PAGE]))
        return {
            "conversation": _views(session, scope, [conversation])[0],
            "messages": [message_view(m, scope.role) for m in rows],
            "has_more": has_more,
        }


def mark_read(principal: Principal, public_id: str) -> dict[str, Any]:
    scope = Scope(principal)
    with database.transaction() as session:
        conversation = load(session, scope, public_id, lock=True)
        newest = session.scalar(select(func.max(Message.id)).where(Message.conversation_id == conversation.id))
        if newest:
            scope.set_last_read(conversation, newest)
        session.flush()
        return _views(session, scope, [conversation])[0]


def send(principal: Principal, public_id: str, body: str) -> dict[str, Any]:
    # الصيدلية الموقوفة تقرأ ولا ترسل.
    scope = Scope(principal, require_active=True)
    with database.transaction() as session:
        conversation = load(session, scope, public_id, lock=True)
        recent = session.scalar(
            select(func.count())
            .select_from(Message)
            .where(
                Message.conversation_id == conversation.id,
                Message.sender_user_ref == principal.user_ref,
                Message.created_at > func.date_sub(func.utc_timestamp(6), literal_column("INTERVAL 60 SECOND")),
            )
        )
        if (recent or 0) >= MAX_PER_MINUTE:
            raise RateLimited("Too many messages. Wait a moment.", code="TOO_MANY_MESSAGES")
        message = Message(
            conversation_id=conversation.id,
            sender_role=scope.role,
            sender_user_ref=principal.user_ref,
            body=body,
        )
        session.add(message)
        session.flush()
        session.refresh(message)
        conversation.last_message_at = message.created_at
        scope.set_last_read(conversation, message.id)
        order = session.get(Order, conversation.order_id) if conversation.order_id else None
        to_pharmacy = scope.role == "PATIENT"
        record_event(
            session,
            OutboxEvent,
            event_type="MessageSent",
            aggregate_type="CONVERSATION",
            aggregate_id=conversation.public_id,
            payload={
                "conversation_ref": conversation.public_id,
                "message_ref": message.public_id,
                "order_ref": order.public_id if order is not None else None,
                "recipient_user_ref": conversation.pharmacy_owner_user_ref if to_pharmacy else conversation.patient_user_ref,
                "recipient_role": "PHARMACY" if to_pharmacy else "PATIENT",
                "sender_role": scope.role,
                "sender_name": conversation.patient_name_snapshot if to_pharmacy else conversation.pharmacy_name_snapshot,
                "preview": body[:140],
                "actor": actor_of(principal),
            },
        )
        session.flush()
        return message_view(message, scope.role)

