"""الأحداث بين الخدمات: شكل الحدث، الـ Outbox (حفظ الحدث مع العملية ثم توصيله)، والـ Inbox (استقباله مرة واحدة).

[قرار المستخدم] بلا وسيط رسائل (RabbitMQ حُذف): عامل كل خدمة يوصّل أحداث الـ outbox بنفسه إلى
الخدمات المشتركة فيها عبر مسار داخلي واحد `POST /internal/v1/events`، ويعيد المحاولة حتى تصل.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

import requests
from flask import Blueprint, request
from sqlalchemy import CheckConstraint, Index, JSON, select, Text, text, UniqueConstraint, update
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, INTEGER, VARCHAR
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Mapped, mapped_column, Session

from medplat.config import platform_settings
from medplat.db import Database, is_duplicate_key, is_unavailable, mysql_error_code
from medplat.internal import INTERNAL_TOKEN_HEADER, require_internal
from medplat.util import to_iso_utc, to_jsonable, utc_now
from medplat.web import current_request_id, DependencyUnavailable, ok, REQUEST_ID_HEADER, ValidationFailed


# ======== شكل الحدث ومن يشترك فيه
# اسم الحدث `<المصدر>.<نوعه>`، مثل `order.OrderDispensed`. كل خدمة مستهلكة تذكر هنا ما يهمها،
# والناشر يوصّل كل حدث لكل خدمة يطابقها: `*` كلمة واحدة، `#` أي عدد من الكلمات.

EVENTS_PATH = "/internal/v1/events"

# مساحة أسماء ثابتة لتوليد معرّفات أحداث حتمية (uuid5): نفس الحدث
# المجدول يولّد نفس event_id في كل مرة، فيمنع UNIQUE تكراره.
_EVENT_NAMESPACE = uuid.UUID("6f1d8c3e-2b5a-4f0e-9c7d-3a2b1c0d9e8f")


# مصدر الحقيقة الوحيد لمن يستمع لماذا.
SUBSCRIPTIONS: dict[str, list[str]] = {
    "health": ["order.OrderDispensed", "order.OrderItemDosePlanned"],
    "notification": [
        "auth.UserRegistered",
        "auth.UserSuspended",
        "auth.UserReactivated",
        "order.*",
        "pharmacy.PharmacyStatusChanged",
        "pharmacy.InventoryLowStock",
        "health.DoseDue",
        "health.MedicationRunningLow",
        "health.DoseScheduleProposed",
        "medication.MedicationRequestAnswered",
        # [قرار المستخدم] مخزون الإدارة نزل إلى حد التنبيه: إشعار لكل أدمن.
        "medication.StockLow",
    ],
}


def _topic_matches(pattern: list[str], key: list[str]) -> bool:
    if not pattern:
        return not key
    head, rest = pattern[0], pattern[1:]
    if head == "#":
        return any(_topic_matches(rest, key[index:]) for index in range(len(key) + 1))
    return bool(key) and head in ("*", key[0]) and _topic_matches(rest, key[1:])


def subscribers_of(key: str) -> list[str]:
    """الخدمات المشتركة في هذا الحدث. أحداث كثيرة بلا مشترك: تُعدّ موصَّلة فورًا."""
    words = key.split(".")
    return [
        service
        for service, patterns in SUBSCRIPTIONS.items()
        if any(_topic_matches(pattern.split("."), words) for pattern in patterns)
    ]


def stable_event_id(*parts: object) -> str:
    return str(uuid.uuid5(_EVENT_NAMESPACE, ":".join(str(part) for part in parts)))


def routing_key(source: str, event_type: str) -> str:
    return f"{source}.{event_type}"


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    event_id: str
    event_type: str
    version: int
    source: str
    aggregate_type: str
    aggregate_id: str
    occurred_at: str
    correlation_id: str | None
    causation_id: str | None
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EventEnvelope":
        return cls(
            event_id=str(uuid.UUID(str(data["event_id"]))),
            event_type=str(data["event_type"]),
            version=int(data.get("version", 1)),
            source=str(data["source"]),
            aggregate_type=str(data.get("aggregate_type", "")),
            aggregate_id=str(data.get("aggregate_id", "")),
            occurred_at=str(data["occurred_at"]),
            correlation_id=data.get("correlation_id"),
            causation_id=data.get("causation_id"),
            payload=dict(data.get("payload") or {}),
        )


# ======== الـ Outbox: الحفظ والتوصيل
# Transactional Outbox (BR-022، NFR-RELIAB-01، §12.1).
#
# 1. الحالة التجارية والحدث يُكتبان في نفس الـ transaction، فلا تغيير بلا حدثه ولا حدث بلا تغييره.
# 2. عامل الخدمة يقرأ الصفوف PENDING بالترتيب ويرسل كل حدث إلى كل خدمة مشتركة فيه.
# 3. يصبح PUBLISHED حين تؤكد كل الخدمات المشتركة استلامه. كل خدمة تُعامَل وحدها، فتوقف
#    واحدة لا يؤخر غيرها. التسليم "مرة على الأقل": إن أُعيد إرسال حدث لخدمة استلمته (بعد إعادة
#    تشغيل العامل مثلًا) يمنع الـ Inbox عندها أثره المزدوج (BR-023).
#
# خدمة مستقبِلة متوقفة **لا تُحسب لها محاولات**: الحدث يبقى PENDING ويصل حين تعود، مهما طال
# توقفها. المحاولات تُحسب فقط حين ترد الخدمة برفض أو بخطأ في معالجة هذا الحدث بعينه، وبعد 10
# منها يصبح FAILED ويحتاج تدخلًا (بدل طابور الرسائل الميتة).

logger = logging.getLogger(__name__)

_UUID = CHAR(36, charset="ascii", collation="ascii_bin")


def define_outbox_model(base: type, prefix: str) -> type:
    """ينشئ نموذج outbox_events لخدمة ما — نفس الشكل في كل القواعد.

    `prefix` يدخل في أسماء القيود فقط، لأن أسماء القيود في MySQL فريدة
    على مستوى القاعدة وقد تُقرأ في رسائل الأخطاء.
    """

    class OutboxEvent(base):  # type: ignore[misc, valid-type]
        __tablename__ = "outbox_events"

        id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
        event_id: Mapped[str] = mapped_column(_UUID, nullable=False)
        aggregate_type: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
        aggregate_id: Mapped[str] = mapped_column(_UUID, nullable=False)
        event_type: Mapped[str] = mapped_column(VARCHAR(128), nullable=False)
        version: Mapped[int] = mapped_column(
            INTEGER(unsigned=True), nullable=False, server_default=text("1")
        )
        correlation_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
        causation_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
        payload: Mapped[dict] = mapped_column(JSON, nullable=False)
        status: Mapped[str] = mapped_column(
            VARCHAR(16), nullable=False, server_default=text("'PENDING'")
        )
        attempts: Mapped[int] = mapped_column(
            INTEGER(unsigned=True), nullable=False, server_default=text("0")
        )
        last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
        occurred_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
        published_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)

        __table_args__ = (
            UniqueConstraint("event_id", name=f"uq_{prefix}_outbox_event_id"),
            Index(f"idx_{prefix}_outbox_status_id", "status", "id"),
            CheckConstraint(
                "status IN ('PENDING', 'PUBLISHED', 'FAILED')", name=f"chk_{prefix}_outbox_status"
            ),
            CheckConstraint("version >= 1", name=f"chk_{prefix}_outbox_version"),
            CheckConstraint(
                "CHAR_LENGTH(TRIM(event_type)) > 0", name=f"chk_{prefix}_outbox_event_type"
            ),
            CheckConstraint(
                "(status = 'PUBLISHED' AND published_at IS NOT NULL) OR "
                "(status <> 'PUBLISHED' AND published_at IS NULL)",
                name=f"chk_{prefix}_outbox_publish_state",
            ),
            CheckConstraint(
                "status <> 'FAILED' OR (last_error IS NOT NULL AND CHAR_LENGTH(TRIM(last_error)) > 0)",
                name=f"chk_{prefix}_outbox_failed_error",
            ),
        )

    OutboxEvent.__name__ = "OutboxEvent"
    OutboxEvent.__qualname__ = "OutboxEvent"
    return OutboxEvent


def record_event(
    session: Session,
    model: type,
    *,
    event_type: str,
    aggregate_type: str,
    aggregate_id: str,
    payload: dict[str, Any],
    correlation_id: str | None = None,
    causation_id: str | None = None,
    event_id: str | None = None,
    occurred_at: datetime | None = None,
    version: int = 1,
) -> Any:
    """يضيف حدثًا إلى الـ outbox داخل الـ transaction الجارية."""
    event = model(
        event_id=event_id or str(uuid.uuid4()),
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        event_type=event_type,
        version=version,
        correlation_id=correlation_id or current_request_id(),
        causation_id=causation_id,
        payload=to_jsonable(payload),
        status="PENDING",
        attempts=0,
        occurred_at=occurred_at or utc_now(),
    )
    session.add(event)
    return event


class _Unreachable(Exception):
    """الخدمة المستقبِلة لا ترد الآن (متوقفة، أو قاعدتها مؤقتًا غير متاحة): لا تُحسب محاولة."""


class OutboxPublisher:
    """يوصّل أحداث الـ outbox لكل خدمة مشتركة فيها، ويعلّمها PUBLISHED حين تستلمها كلها.

    - لا يمسك transaction أثناء الإرسال: يقرأ الأحداث المعلقة، يرسل، ثم يعلّم ما وصل.
      إن توقف العامل بين الإرسال والتعليم يُعاد الإرسال، والـ inbox عند المستقبِل يتجاهله.
    - كل خدمة مشتركة تُعامَل وحدها (كما كانت طوابير RabbitMQ): توقف health لا يؤخر إشعارات
      notification. ما استلمته خدمة يُحفظ في الذاكرة فلا يُرسل لها ثانية، وإن أُعيد بعد إعادة
      تشغيل العامل فالـ inbox عندها يتجاهله.
    - خدمة لا ترد: يبقى الحدث PENDING بلا عدّ محاولة، ويُعاد حين ترجع.
    - خدمة ترفض الحدث (رد غير 2xx وغير 503): محاولة تُحسب، بانتظار يتضاعف حتى دقيقة،
      وبعد 10 محاولات يصير FAILED مع سبب الرفض.
    """

    MAX_ATTEMPTS = 10
    MAX_BACKOFF_SECONDS = 60.0

    def __init__(
        self,
        *,
        database: Database,
        model: type,
        source: str,
        batch_size: int = 50,
        poll_interval: float = 1.0,
        timeout: tuple[float, float] = (2.0, 15.0),
    ) -> None:
        self.database = database
        self.model = model
        self.source = source
        self.batch_size = batch_size
        self.poll_interval = poll_interval
        self.timeout = timeout
        self._session = requests.Session()
        self._down: set[str] = set()
        self._acked: dict[str, set[str]] = {}
        self._retry_at: dict[str, float] = {}

    def _envelope(self, row: Any) -> EventEnvelope:
        return EventEnvelope(
            event_id=row.event_id,
            event_type=row.event_type,
            version=row.version,
            source=self.source,
            aggregate_type=row.aggregate_type,
            aggregate_id=row.aggregate_id,
            occurred_at=to_iso_utc(row.occurred_at),
            correlation_id=row.correlation_id,
            causation_id=row.causation_id,
            payload=row.payload or {},
        )

    def _deliver(self, service: str, envelope: EventEnvelope) -> None:
        """يرسل الحدث لخدمة واحدة. يرمي _Unreachable إن لم ترد، و RuntimeError إن رفضته."""
        headers = {INTERNAL_TOKEN_HEADER: platform_settings().internal_api_token}
        if envelope.correlation_id:
            headers[REQUEST_ID_HEADER] = envelope.correlation_id
        try:
            response = self._session.post(
                platform_settings().service_urls[service] + EVENTS_PATH,
                json=envelope.to_dict(),
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise _Unreachable(type(exc).__name__) from exc
        if response.status_code == 503:
            raise _Unreachable("503")
        if not 200 <= response.status_code < 300:
            raise RuntimeError(f"{service} answered {response.status_code}: {response.text[:300]}")
        if service in self._down:
            self._down.discard(service)
            logger.info("%s-service is reachable again; delivering its pending events.", service)

    def _pending(self, after: int) -> list[Any]:
        model = self.model
        with self.database.transaction() as session:
            return list(
                session.scalars(
                    select(model)
                    .where(model.status == "PENDING", model.id > after)
                    .order_by(model.id)
                    .limit(self.batch_size)
                ).all()
            )

    def _mark_published(self, row_ids: list[int]) -> None:
        model = self.model
        with self.database.transaction() as session:
            session.execute(
                update(model)
                .where(model.id.in_(row_ids), model.status == "PENDING")
                .values(status="PUBLISHED", published_at=utc_now())
            )

    def _mark_rejected(self, row: Any, error: str) -> None:
        model = self.model
        attempts = row.attempts + 1
        failed = attempts >= self.MAX_ATTEMPTS
        with self.database.transaction() as session:
            session.execute(
                update(model)
                .where(model.id == row.id, model.status == "PENDING")
                .values(attempts=attempts, last_error=error[:2000], status="FAILED" if failed else "PENDING")
            )
        if failed:
            logger.error("Outbox event %s marked FAILED: %s", row.event_id, error[:300])
            self._forget(row.event_id)
        else:
            logger.warning("Outbox event %s rejected (attempt %d): %s", row.event_id, attempts, error[:300])
            self._retry_at[row.event_id] = time.monotonic() + min(2.0 ** attempts, self.MAX_BACKOFF_SECONDS)

    def _forget(self, event_id: str) -> None:
        self._acked.pop(event_id, None)
        self._retry_at.pop(event_id, None)

    def _send(self, row: Any, unreachable: set[str]) -> bool:
        """يوصّل صفًا واحدًا لكل من لم يستلمه بعد. يرجع True إن استلمه الجميع."""
        targets = subscribers_of(routing_key(self.source, row.event_type))
        acked = self._acked.setdefault(row.event_id, set())
        envelope = self._envelope(row)
        complete = True
        for service in targets:
            if service in acked:
                continue
            if service in unreachable:
                complete = False
                continue
            try:
                self._deliver(service, envelope)
            except _Unreachable as exc:
                # لا نطرق بابها لبقية الأحداث في هذه الدورة: تُجرَّب في الدورة التالية.
                unreachable.add(service)
                complete = False
                if service not in self._down:
                    self._down.add(service)
                    logger.warning("%s-service unreachable (%s); its events stay PENDING until it is back.", service, exc)
                continue
            acked.add(service)
        return complete

    def publish_batch(self) -> int:
        """دورة توصيل: تمر على كل الأحداث المعلقة بالترتيب. ترجع عدد ما اكتمل توصيله."""
        delivered = 0
        unreachable: set[str] = set()
        after = 0
        now = time.monotonic()
        while True:
            rows = self._pending(after)
            done: list[Any] = []
            for row in rows:
                after = row.id
                if self._retry_at.get(row.event_id, 0.0) > now:
                    continue
                try:
                    complete = self._send(row, unreachable)
                except RuntimeError as exc:
                    self._mark_rejected(row, str(exc))
                    continue
                if complete:
                    done.append(row)
            if done:
                self._mark_published([row.id for row in done])
                for row in done:
                    self._forget(row.event_id)
                delivered += len(done)
            if len(rows) < self.batch_size:
                return delivered

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                if self.publish_batch() == 0:
                    stop.wait(self.poll_interval)
            except OperationalError as exc:
                logger.warning("Database unavailable for outbox publisher: %s", exc.orig)
                stop.wait(5.0)
            except Exception:
                logger.exception("Unexpected outbox publisher error")
                stop.wait(5.0)


# ======== الـ Inbox: الاستقبال
# Inbox: استهلاك الأحداث مرة واحدة فعليًا (BR-023، NFR-RELIAB-02، §12.2).
#
# صف الـ inbox وأثر الحدث يُكتبان في نفس الـ transaction. إن وصل الحدث
# مرة ثانية يصطدم إدخال الـ inbox بقيد UNIQUE على event_id، فيُعرف أنه
# عولج ويُرد بالنجاح دون أي أثر. وإن فشل الأثر يُلغى صف الـ inbox معه،
# فيعيد الناشر المحاولة لاحقًا كأن الحدث لم يصل.


Handler = Callable[[Session, EventEnvelope], None]


def define_inbox_model(base: type, prefix: str) -> type:
    class InboxEvent(base):  # type: ignore[misc, valid-type]
        __tablename__ = "inbox_events"

        id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
        event_id: Mapped[str] = mapped_column(
            CHAR(36, charset="ascii", collation="ascii_bin"), nullable=False
        )
        event_type: Mapped[str] = mapped_column(VARCHAR(128), nullable=False)
        source: Mapped[str] = mapped_column(VARCHAR(64), nullable=False)
        received_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)
        processed_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), nullable=False)

        __table_args__ = (UniqueConstraint("event_id", name=f"uq_{prefix}_inbox_event_id"),)

    InboxEvent.__name__ = "InboxEvent"
    InboxEvent.__qualname__ = "InboxEvent"
    return InboxEvent


class EventConsumer:
    """مستقبِل أحداث خدمة: مسار `POST /internal/v1/events` في الـ API نفسها (blueprint())."""

    def __init__(
        self,
        *,
        database: Database,
        inbox_model: type,
        inbox_constraint: str,
        service: str,
        handlers: dict[str, Handler],
        fallback: Handler | None = None,
    ) -> None:
        if service not in SUBSCRIPTIONS:
            raise ValueError(f"Service {service} has no entry in SUBSCRIPTIONS.")
        self.database = database
        self.inbox_model = inbox_model
        self.inbox_constraint = inbox_constraint
        self.service = service
        self.handlers = handlers
        self.fallback = fallback

    def process(self, envelope: EventEnvelope) -> str:
        """يعالج حدثًا واحدًا. يرجع processed أو duplicate أو ignored.

        منفصلة عن HTTP عمدًا حتى تُختبر مباشرة.
        """
        handler = self.handlers.get(f"{envelope.source}.{envelope.event_type}") or self.fallback
        if handler is None:
            return "ignored"

        for attempt in (1, 2):
            now = utc_now()
            try:
                with self.database.transaction() as session:
                    session.add(
                        self.inbox_model(
                            event_id=envelope.event_id,
                            event_type=envelope.event_type,
                            source=envelope.source,
                            received_at=now,
                            processed_at=now,
                        )
                    )
                    session.flush()
                    handler(session, envelope)
            except IntegrityError as exc:
                if is_duplicate_key(exc, self.inbox_constraint):
                    return "duplicate"
                # تعارض قيد فريد آخر في أثر الحدث = سباق مع مستهلك ثانٍ أنشأ نفس
                # الصف للتو (مثل أول صرف لنفس الدواء). المحاولة الثانية ترى صفه
                # فتزيده بدل أن تنشئه؛ بدونها يُرفض الحدث وتُحسب عليه محاولة بلا داعٍ.
                if attempt == 1 and mysql_error_code(exc) == 1062:
                    continue
                raise
            return "processed"
        raise RuntimeError("unreachable")  # pragma: no cover

    def blueprint(self) -> Blueprint:
        bp = Blueprint("events_inbox", __name__, url_prefix="/internal/v1")

        @bp.post("/events")
        @require_internal
        def receive_event():
            try:
                envelope = EventEnvelope.from_dict(request.get_json(force=True))
            except Exception as exc:
                raise ValidationFailed("Malformed event.") from exc
            try:
                outcome = self.process(envelope)
            except OperationalError as exc:
                if is_unavailable(exc):
                    # قاعدتنا مؤقتًا غير متاحة: الناشر يعيد المحاولة بلا أن يحسبها.
                    raise DependencyUnavailable("The database is unavailable.") from exc
                logger.exception("Permanent DB error for %s %s", envelope.event_type, envelope.event_id)
                raise
            except Exception:
                logger.exception("Handler failed for %s %s", envelope.event_type, envelope.event_id)
                raise
            if outcome != "ignored":
                logger.info("%s %s %s", outcome, envelope.event_type, envelope.event_id)
            return ok({"status": outcome})

        return bp
