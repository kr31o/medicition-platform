"""منطق الصيدلية: الملف، دورة الحالة، والبحث عن الصيدليات الأقرب."""

from __future__ import annotations

import hashlib

from datetime import datetime
from typing import Any

from sqlalchemy import func, literal, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import hours
from app.config import settings
from app.models import OutboxEvent
from app.models import (
    ACTIVE,
    PENDING_APPROVAL,
    PHARMACY_NUMBER_PREFIX,
    REJECTED,
    SUSPENDED,
    Pharmacy,
    PharmacyDocument,
    PharmacyStatusHistory,
    system_number,
    temporary_number,
)
from medplat.db import is_duplicate_key
from medplat.web import Conflict, NotFound
from medplat.events import record_event
from medplat.security import Principal, actor_of
from medplat.util import utc_now

# رقم الترخيص ليس بينها: يولّده النظام عند إنشاء الملف ولا يقبله من العميل.
PROFILE_FIELDS = ("name", "phone", "city", "address_line", "latitude", "longitude", *hours.HOURS_FIELDS)

# الانتقالات المسموحة: (الإجراء) → (من، إلى، من يملكه، هل السبب إلزامي)
TRANSITIONS: dict[str, tuple[str, str, str, bool]] = {
    "approve": (PENDING_APPROVAL, ACTIVE, "ADMIN", False),
    "reject": (PENDING_APPROVAL, REJECTED, "ADMIN", True),
    "suspend": (ACTIVE, SUSPENDED, "ADMIN", True),
    "reinstate": (SUSPENDED, ACTIVE, "ADMIN", False),
    "resubmit": (REJECTED, PENDING_APPROVAL, "PHARMACY", False),
}


# ----------------------------------------------------------------------------- views


def public_view(pharmacy: Pharmacy) -> dict[str, Any]:
    """ما يراه المريض: بيانات التواصل والموقع والدوام."""
    return {
        "id": pharmacy.public_id,
        "name": pharmacy.name,
        "phone": pharmacy.phone,
        "city": pharmacy.city,
        "address_line": pharmacy.address_line,
        "latitude": pharmacy.latitude,
        "longitude": pharmacy.longitude,
        "opening_hours": hours.hours_view(pharmacy),
        "open_now": hours.status(pharmacy, datetime.now(settings().timezone)),
    }


def owner_view(pharmacy: Pharmacy) -> dict[str, Any]:
    return {
        **public_view(pharmacy),
        "owner_user_ref": pharmacy.owner_user_ref,
        "license_number": pharmacy.license_number,
        "status": pharmacy.status,
        "status_reason": pharmacy.status_reason,
        "status_changed_at": pharmacy.status_changed_at,
        "created_at": pharmacy.created_at,
        "updated_at": pharmacy.updated_at,
    }


def history_view(row: PharmacyStatusHistory) -> dict[str, Any]:
    return {
        "from_status": row.from_status,
        "to_status": row.to_status,
        "reason": row.reason,
        "actor_role": row.actor_role,
        "actor_ref": row.actor_ref,
        "changed_at": row.changed_at,
    }


# ----------------------------------------------------------------------------- loading


def by_owner(session: Session, user_ref: str, *, lock: bool = False) -> Pharmacy | None:
    statement = select(Pharmacy).where(Pharmacy.owner_user_ref == user_ref)
    if lock:
        statement = statement.with_for_update()
    return session.scalar(statement)


def own_pharmacy(session: Session, principal: Principal, *, lock: bool = False) -> Pharmacy:
    pharmacy = by_owner(session, principal.user_ref, lock=lock)
    if pharmacy is None:
        raise NotFound("Pharmacy profile has not been created yet.", code="PHARMACY_PROFILE_NOT_FOUND")
    return pharmacy


def by_public_id(session: Session, public_id: str, *, lock: bool = False) -> Pharmacy:
    statement = select(Pharmacy).where(Pharmacy.public_id == public_id)
    if lock:
        statement = statement.with_for_update()
    pharmacy = session.scalar(statement)
    if pharmacy is None:
        raise NotFound("Pharmacy not found.", code="PHARMACY_NOT_FOUND")
    return pharmacy


def history(session: Session, pharmacy: Pharmacy) -> list[PharmacyStatusHistory]:
    return list(
        session.scalars(
            select(PharmacyStatusHistory)
            .where(PharmacyStatusHistory.pharmacy_id == pharmacy.id)
            .order_by(PharmacyStatusHistory.id)
        ).all()
    )


# ----------------------------------------------------------------------------- profile


def _conflict_from(exc: IntegrityError) -> Conflict | None:
    if is_duplicate_key(exc, "uq_pharmacies_owner_user_ref"):
        return Conflict("A pharmacy profile already exists for this account.", code="PHARMACY_PROFILE_EXISTS")
    if is_duplicate_key(exc, "uq_pharmacies_license_key"):
        return Conflict(
            "Another pharmacy is already registered with this license number.",
            code="PHARMACY_LICENSE_EXISTS",
        )
    return None


def _add_history(
    session: Session,
    pharmacy: Pharmacy,
    *,
    from_status: str | None,
    to_status: str,
    reason: str | None,
    principal: Principal | None,
) -> None:
    actor = actor_of(principal)
    session.add(
        PharmacyStatusHistory(
            pharmacy_id=pharmacy.id,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            actor_ref=actor["ref"],
            actor_role=actor["role"],
            changed_at=pharmacy.status_changed_at,
        )
    )


def create_profile(session: Session, principal: Principal, values: dict[str, Any]) -> Pharmacy:
    now = utc_now()
    pharmacy = Pharmacy(
        owner_user_ref=principal.user_ref,
        license_number=temporary_number(),
        status=PENDING_APPROVAL,
        status_changed_at=now,
        **values,
    )
    session.add(pharmacy)
    try:
        session.flush()
        # رقم الترخيص من رقم الصف، في نفس الـ transaction: لا يُرى الرقم المؤقت خارجها.
        pharmacy.license_number = system_number(PHARMACY_NUMBER_PREFIX, pharmacy.id)
        session.flush()
    except IntegrityError as exc:
        conflict = _conflict_from(exc)
        if conflict:
            raise conflict from exc
        raise
    _add_history(session, pharmacy, from_status=None, to_status=PENDING_APPROVAL, reason=None, principal=principal)
    record_event(
        session,
        OutboxEvent,
        event_type="PharmacyRegistered",
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "owner_user_ref": pharmacy.owner_user_ref,
            "name": pharmacy.name,
            "status": pharmacy.status,
            "actor": actor_of(principal),
        },
        occurred_at=now,
    )
    return pharmacy


def update_profile(session: Session, principal: Principal, changes: dict[str, Any]) -> Pharmacy:
    pharmacy = own_pharmacy(session, principal, lock=True)
    changed = [key for key, value in changes.items() if getattr(pharmacy, key) != value]
    for key in changed:
        setattr(pharmacy, key, changes[key])
    if not changed:
        return pharmacy
    try:
        session.flush()
    except IntegrityError as exc:
        conflict = _conflict_from(exc)
        if conflict:
            raise conflict from exc
        raise
    record_event(
        session,
        OutboxEvent,
        event_type="PharmacyProfileUpdated",
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "owner_user_ref": pharmacy.owner_user_ref,
            "changed_fields": changed,
            "actor": actor_of(principal),
        },
    )
    return pharmacy


# ----------------------------------------------------------------------------- status


def review_token_of(session: Session, pharmacy: Pharmacy) -> str:
    """بصمة ما يراجعه الأدمن: الاسم ورقم الترخيص وكل وثيقة (معرّفها وبصمتها)."""
    rows = session.execute(
        select(PharmacyDocument.public_id, PharmacyDocument.document_type, PharmacyDocument.sha256)
        .where(PharmacyDocument.pharmacy_id == pharmacy.id)
        .order_by(PharmacyDocument.public_id)
    ).all()
    material = "\n".join(
        [pharmacy.public_id, pharmacy.name, pharmacy.license_number]
        + [f"{doc_id}:{doc_type}:{digest}" for doc_id, doc_type, digest in rows]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def change_status(
    session: Session,
    pharmacy: Pharmacy,
    *,
    action: str,
    reason: str | None,
    principal: Principal,
    review_token: str | None = None,
) -> Pharmacy:
    """ينفذ انتقال حالة على صف مقفول بـ FOR UPDATE.

    القفل ضروري هنا لأن القرار يعتمد على الحالة الحالية: أدمنان يضغطان
    "اعتماد" و"رفض" في نفس اللحظة يجب أن ينجح أحدهما ويتلقى الآخر 409،
    لا أن تنتهي الصيدلية مرفوضة وفي سجلها اعتماد.
    """
    from_status, to_status, _, _ = TRANSITIONS[action]
    if pharmacy.status != from_status:
        raise Conflict(
            f"Cannot {action} a pharmacy whose status is {pharmacy.status}.",
            code="PHARMACY_STATUS_CONFLICT",
            details={"status": pharmacy.status, "action": action},
        )

    if action == "approve":
        # الأدمن يعتمد ما راجعه هو لا ما صار إليه الملف بعد ذلك: الاسم والوثائق
        # قابلة للتعديل ما دامت الصيدلية معلّقة، فالاعتماد يحمل بصمة ما عُرض
        # عليه ويُرفض إن تغيّر شيء منذ ذلك (لا TOCTOU).
        if review_token != review_token_of(session, pharmacy):
            raise Conflict(
                "The pharmacy profile or its documents changed since you opened it. Review it again.",
                code="PHARMACY_CHANGED_SINCE_REVIEW",
            )
        has_license = session.scalar(
            select(func.count())
            .select_from(PharmacyDocument)
            .where(
                PharmacyDocument.pharmacy_id == pharmacy.id,
                PharmacyDocument.document_type == "PHARMACY_LICENSE",
            )
        )
        if not has_license:
            raise Conflict(
                "A pharmacy license document must be uploaded before approval.",
                code="PHARMACY_LICENSE_DOCUMENT_REQUIRED",
            )

    now = utc_now()
    pharmacy.status = to_status
    pharmacy.status_reason = reason if to_status in (REJECTED, SUSPENDED) else None
    pharmacy.status_changed_at = now
    try:
        session.flush()
    except IntegrityError as exc:
        # إعادة تقديم مرفوضة يعود فيها رقم الترخيص للقيد الفريد. الأرقام المولّدة لا
        # تتكرر؛ يبقى هذا لصيدليات كُتب رقمها باليد قبل التوليد: تعارض لا خطأ داخلي.
        conflict = _conflict_from(exc)
        if conflict:
            raise conflict from exc
        raise
    _add_history(session, pharmacy, from_status=from_status, to_status=to_status, reason=reason, principal=principal)
    record_event(
        session,
        OutboxEvent,
        event_type="PharmacyStatusChanged",
        aggregate_type="PHARMACY",
        aggregate_id=pharmacy.public_id,
        payload={
            "pharmacy_ref": pharmacy.public_id,
            "owner_user_ref": pharmacy.owner_user_ref,
            "name": pharmacy.name,
            "action": action,
            "from_status": from_status,
            "to_status": to_status,
            "reason": reason,
            "actor": actor_of(principal),
        },
        occurred_at=now,
    )
    return pharmacy


# ----------------------------------------------------------------------------- listing


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def admin_list(
    session: Session, *, status: str | None, query: str | None, limit: int, offset: int
) -> tuple[list[Pharmacy], int]:
    conditions = []
    if status:
        conditions.append(Pharmacy.status == status)
    if query:
        term = f"%{_escape_like(query)}%"
        conditions.append(
            or_(
                Pharmacy.name.like(term, escape="\\"),
                Pharmacy.license_number.like(term, escape="\\"),
                Pharmacy.city.like(term, escape="\\"),
            )
        )
    total = session.scalar(select(func.count()).select_from(Pharmacy).where(*conditions)) or 0
    # الأقدم أولًا: طابور المراجعة يُخدم بترتيب الوصول.
    rows = session.scalars(
        select(Pharmacy).where(*conditions).order_by(Pharmacy.created_at, Pharmacy.id).limit(limit).offset(offset)
    ).all()
    return list(rows), int(total)


def status_counts(session: Session) -> dict[str, int]:
    rows = session.execute(select(Pharmacy.status, func.count()).group_by(Pharmacy.status)).all()
    counts = {status: 0 for status in (PENDING_APPROVAL, ACTIVE, REJECTED, SUSPENDED)}
    counts.update({status: int(count) for status, count in rows})
    return counts


def directory(
    session: Session,
    *,
    latitude: float | None,
    longitude: float | None,
    query: str | None,
    limit: int,
    offset: int,
) -> tuple[list[tuple[Pharmacy, float | None]], int]:
    """دليل الصيدليات النشطة كلها للمريض، بلا حد للمسافة.

    مع نقطة المريض: الأقرب أولًا ومع كل صيدلية بُعدها بالكم (خط مستقيم على الكرة).
    بلا نقطة: بالاسم. النقطة تُستعمل لهذا الترتيب فقط ولا تُحفظ (BR-006).
    """
    conditions = [Pharmacy.status == ACTIVE]
    if query:
        contains = f"%{_escape_like(query)}%"
        conditions.append(
            or_(
                Pharmacy.name.like(contains, escape="\\"),
                Pharmacy.city.like(contains, escape="\\"),
                Pharmacy.address_line.like(contains, escape="\\"),
            )
        )
    total = session.scalar(select(func.count()).select_from(Pharmacy).where(*conditions)) or 0

    if latitude is None or longitude is None:
        rows = session.scalars(
            select(Pharmacy).where(*conditions).order_by(Pharmacy.name, Pharmacy.id).limit(limit).offset(offset)
        ).all()
        return [(pharmacy, None) for pharmacy in rows], int(total)

    distance_m = func.ST_Distance_Sphere(
        func.Point(Pharmacy.longitude, Pharmacy.latitude),
        func.Point(literal(longitude), literal(latitude)),
    )
    rows = session.execute(
        select(Pharmacy, distance_m.label("distance_m"))
        .where(*conditions)
        .order_by(distance_m, Pharmacy.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return [(pharmacy, round(float(meters) / 1000, 2)) for pharmacy, meters in rows], int(total)


def offers_anywhere(
    session: Session,
    *,
    medication_refs: list[str],
    latitude: float | None,
    longitude: float | None,
    quantity: int = 1,
) -> list[tuple[Any, Pharmacy, float | None]]:
    """[قرار المستخدم] البحث الموحّد: كل صيدلية معتمدة تعرض أيًّا من الأدوية بالكمية المطلوبة.

    يرجع (صنف المخزون، الصيدلية، المسافة بالكم أو None بلا نقطة للمريض)، الأقرب أولًا إن عُرفت
    النقطة، وإلا الأرخص. بلا حد للمسافة: المريض يرى كل الصيدليات المسجلة التي فيها دواؤه.
    """
    from app.models import InventoryItem

    if not medication_refs:
        return []
    conditions = [
        InventoryItem.medication_ref.in_(medication_refs),
        InventoryItem.is_available.is_(True),
        InventoryItem.quantity >= quantity,
        Pharmacy.status == ACTIVE,
    ]
    joined = select(InventoryItem, Pharmacy).join(Pharmacy, Pharmacy.public_id == InventoryItem.pharmacy_ref)
    if latitude is None or longitude is None:
        rows = session.execute(joined.where(*conditions).order_by(InventoryItem.unit_price, Pharmacy.name, InventoryItem.id)).all()
        return [(item, pharmacy, None) for item, pharmacy in rows]
    distance_m = func.ST_Distance_Sphere(
        func.Point(Pharmacy.longitude, Pharmacy.latitude),
        func.Point(literal(longitude), literal(latitude)),
    )
    rows = session.execute(
        select(InventoryItem, Pharmacy, distance_m.label("distance_m"))
        .join(Pharmacy, Pharmacy.public_id == InventoryItem.pharmacy_ref)
        .where(*conditions)
        .order_by(distance_m, InventoryItem.id)
    ).all()
    return [(item, pharmacy, round(float(meters) / 1000, 2)) for item, pharmacy, meters in rows]


def nearest_offers(
    session: Session,
    *,
    medication_ref: str,
    quantity: int,
    latitude: float,
    longitude: float,
    limit: int,
) -> list[tuple[Any, Pharmacy, float]]:
    """أقرب صيدليات نشطة تعرض الدواء بالكمية المطلوبة، بلا حد للمسافة."""
    from app.models import InventoryItem

    distance_m = func.ST_Distance_Sphere(
        func.Point(Pharmacy.longitude, Pharmacy.latitude),
        func.Point(literal(longitude), literal(latitude)),
    )
    rows = session.execute(
        select(InventoryItem, Pharmacy, distance_m.label("distance_m"))
        .join(Pharmacy, Pharmacy.public_id == InventoryItem.pharmacy_ref)
        .where(
            InventoryItem.medication_ref == medication_ref,
            InventoryItem.is_available.is_(True),
            InventoryItem.quantity >= quantity,
            Pharmacy.status == ACTIVE,
        )
        .order_by(distance_m, Pharmacy.id)
        .limit(limit)
    ).all()
    return [(item, pharmacy, round(float(meters) / 1000, 2)) for item, pharmacy, meters in rows]
