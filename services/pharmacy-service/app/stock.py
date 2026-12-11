"""منطق المخزون: العناصر، الحركات، الخصم الذري، والتراجع عنه."""

from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

from sqlalchemy import and_, exists, func, literal_column, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.config import settings
from app.models import DISPENSE, DISPENSE_REVERSAL, INITIAL, InventoryItem, OutboxEvent, RESTOCK, StockMovement
from medplat.db import is_duplicate_key
from medplat.web import ApiError, Conflict, DependencyUnavailable, NotFound
from medplat.internal import InternalClient
from medplat.events import record_event
from medplat.security import Principal, actor_of

logger = logging.getLogger(__name__)

MAX_QUANTITY = 1_000_000


class InsufficientStock(ApiError):
    status, code = 409, "INSUFFICIENT_STOCK"


class AdminStockShortage(ApiError):
    """[قرار المستخدم] مخزون الإدارة لا يكفي ما تريد الصيدلية إضافته."""

    status, code = 409, "ADMIN_STOCK_SHORTAGE"


# ----------------------------------------------------------------------------- [قرار المستخدم] من مخزون الإدارة
#
# كل ما تضيفه الصيدلية إلى مخزونها (صنف جديد بكمية، أو توريد) تأخذه من مخزون الإدارة في
# medication-service، فينقص هناك. قاعدتان، فثلاث خطوات (كما في الصرف):
#   1. نطلب التوريد هناك بمفتاح جديد: يُخصم كله أو لا شيء (PENDING).
#   2. نحفظ الكمية هنا وحركاتها تحمل المفتاح نفسه (reference_ref).
#   3. نؤكد التوريد هناك. وإن فشل الحفظ هنا نعيده فورًا.
# وإن انقطع شيء بين الخطوات، فمهمة medication-service الدورية تسألنا عن المفتاح
# (/internal/v1/inventory/supplies/status): وجدت حركاته هنا؟ يُؤكَّد. لم توجد؟ تعود الكمية.
# الحفظ هنا يستغرق أجزاء من الثانية، والمهمة لا تسأل عن توريد قبل أن يمر عليه دقيقتان،
# فلا تسابق حفظًا ما زال جاريًا.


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
    """أفضل جهد: إن لم يصل التأكيد أو الإرجاع فالمهمة الدورية هناك تحسمه بسؤالنا."""
    path = f"/internal/v1/stock/supplies/{supply_ref}/" + ("confirm" if saved else "return")
    try:
        InternalClient("medication").post(path, json=None if saved else {"reason": "The pharmacy could not save this supply"})
    except DependencyUnavailable:
        logger.warning("Supply %s %s postponed: medication-service unavailable.", supply_ref, "confirmation" if saved else "return")


@contextmanager
def from_admin_stock(pharmacy_ref: str, pharmacy_name: str, lines: list[tuple[str, int]]) -> Iterator[str | None]:
    """يأخذ الأسطر من مخزون الإدارة، ويرجع مفتاح التوريد لتحمله حركات الحفظ هنا.

    with from_admin_stock(...) as supply_ref:
        with database.transaction() as session:
            ... الحفظ هنا ...
    الخروج بلا خطأ يؤكد التوريد، والخروج بخطأ يعيده. أسطر بلا كمية لا تمر بالمخزون (None).
    """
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


def available_at(session: Session, medication_ref: str, *, limit: int = 3) -> list[str]:
    """[قرار المستخدم] أسماء صيدليات معتمدة تعرض الدواء الآن (لطلبات الإدارة: «موجود في …»)."""
    from app.models import ACTIVE, Pharmacy

    return list(
        session.scalars(
            select(Pharmacy.name)
            .join(InventoryItem, InventoryItem.pharmacy_ref == Pharmacy.public_id)
            .where(
                InventoryItem.medication_ref == medication_ref,
                InventoryItem.is_available.is_(True),
                InventoryItem.quantity > 0,
                Pharmacy.status == ACTIVE,
            )
            .order_by(Pharmacy.name)
            .limit(limit)
        ).all()
    )


def supplies_status(session: Session, refs: list[str]) -> dict[str, dict[str, bool]]:
    """لمهمة medication-service: هل حُفظت حركات كل توريد هنا؟"""
    found = set(
        session.scalars(
            select(StockMovement.reference_ref).where(
                StockMovement.reference_ref.in_(refs), StockMovement.movement_type.in_((INITIAL, RESTOCK))
            )
        ).all()
    )
    return {ref: {"committed": ref in found} for ref in refs}


# ----------------------------------------------------------------------------- views


def medication_info(refs: list[str], *, strict: bool = False) -> dict[str, dict[str, Any]]:
    """بيانات الأدوية من الكتالوج.

    للعرض (strict=False): إن تعطل الكتالوج تُعرض الكميات بلا أسماء بدل 503.
    للقرار (strict=True، إضافة صنف): تعطل الكتالوج 503 لا "الدواء غير موجود" —
    وإلا قيل للصيدلية إن مدخلها خاطئ وهو صحيح (§15.2).
    """
    if not refs:
        return {}
    try:
        response = InternalClient("medication").post(
            "/internal/v1/medications/lookup", json={"ids": sorted(set(refs))[:100]}
        )
    except DependencyUnavailable:
        if strict:
            raise
        logger.warning("Medication catalog unavailable; returning inventory without names.")
        return {}
    if not response.ok:
        if strict:
            raise DependencyUnavailable("The medication catalog could not be checked right now.")
        return {}
    return {item["id"]: item for item in response.data.get("items", [])}


def medication_info_all(refs: list[str]) -> dict[str, dict[str, Any]]:
    """مثل medication_info لأي عدد من الأدوية (الكتالوج يقبل 100 معرّف في الطلب). للقرار: تعطله 503."""
    unique = sorted(set(refs))
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(unique), 100):
        found.update(medication_info(unique[start : start + 100], strict=True))
    return found


def item_view(item: InventoryItem, medications: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": item.public_id,
        "medication_id": item.medication_ref,
        "medication": medications.get(item.medication_ref),
        "quantity": item.quantity,
        "unit_price": item.unit_price,
        "currency": settings().currency,
        "is_available": item.is_available,
        "low_stock_threshold": item.low_stock_threshold,
        "is_low_stock": item.quantity <= item.low_stock_threshold,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def movement_view(movement: StockMovement) -> dict[str, Any]:
    return {
        "id": movement.public_id,
        "movement_type": movement.movement_type,
        "quantity_delta": movement.quantity_delta,
        "quantity_after": movement.quantity_after,
        "reason": movement.reason,
        "order_id": movement.order_ref,
        "actor_role": movement.actor_role,
        "created_at": movement.created_at,
    }


# ----------------------------------------------------------------------------- loading


def get_item(session: Session, pharmacy_ref: str, public_id: str, *, lock: bool = False) -> InventoryItem:
    """العنصر ضمن صيدلية صاحب الـ token فقط؛ عنصر صيدلية أخرى = غير موجود (FR-INV-09)."""
    statement = select(InventoryItem).where(
        InventoryItem.pharmacy_ref == pharmacy_ref, InventoryItem.public_id == public_id
    )
    if lock:
        statement = statement.with_for_update()
    item = session.scalar(statement)
    if item is None:
        raise NotFound("Inventory item not found.", code="INVENTORY_ITEM_NOT_FOUND")
    return item


def list_items(
    session: Session,
    pharmacy_ref: str,
    *,
    medication_refs: list[str] | None,
    low_stock: bool,
    limit: int,
    offset: int,
) -> tuple[list[InventoryItem], int]:
    conditions = [InventoryItem.pharmacy_ref == pharmacy_ref]
    if medication_refs is not None:
        if not medication_refs:
            return [], 0
        conditions.append(InventoryItem.medication_ref.in_(medication_refs))
    if low_stock:
        conditions.append(InventoryItem.quantity <= InventoryItem.low_stock_threshold)
    total = session.scalar(select(func.count()).select_from(InventoryItem).where(*conditions)) or 0
    rows = session.scalars(
        select(InventoryItem)
        .where(*conditions)
        # المنخفض أولًا (ما يحتاج توريدًا)، ثم ترتيب ثابت بالمعرّف للصفحات.
        .order_by((InventoryItem.quantity <= InventoryItem.low_stock_threshold).desc(), InventoryItem.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), int(total)


# ----------------------------------------------------------------------------- movements


def _apply_delta(session: Session, item_id: int, delta: int, *, enforce_max: bool = True) -> int | None:
    """يغيّر الكمية ذريًا. يرجع الكمية الجديدة، أو None إن كان سيجعلها سالبة.

    الشرط داخل UPDATE نفسه: MySQL تقفل الصف وتقيّم الشرط على القيمة
    الحالية، فطلبان متزامنان على آخر علبة لا ينجحان معًا أبدًا (FR-INV-07).
    """
    statement = update(InventoryItem).where(InventoryItem.id == item_id)
    if delta < 0:
        statement = statement.where(InventoryItem.quantity >= -delta).values(
            quantity=InventoryItem.quantity - (-delta)
        )
    else:
        if enforce_max:
            statement = statement.where(InventoryItem.quantity + delta <= MAX_QUANTITY)
        statement = statement.values(quantity=InventoryItem.quantity + delta)
    result = session.execute(statement.execution_options(synchronize_session=False))
    if result.rowcount == 0:
        return None
    return int(session.scalar(select(InventoryItem.quantity).where(InventoryItem.id == item_id)))


def _low_stock_event(
    session: Session,
    item: InventoryItem,
    *,
    before: int | None,
    after: int,
    owner_user_ref: str | None,
    principal: Principal | None,
    before_threshold: int | None = None,
) -> None:
    """يُطلق فقط عند عبور الحد نزولًا، لا مع كل حركة تحته — وإلا غرقت الصيدلية بالإشعارات.

    `before_threshold`: الحد قبل التغيير. رفع الحد فوق الكمية الحالية (أو صنف
    جديد كميته تحت الحد) عبورٌ أيضًا: الصنف صار منخفضًا دون أي حركة، ولولا
    هذا لما وصل التنبيه أبدًا حتى يُورَّد ثم ينخفض من جديد.
    """
    threshold = item.low_stock_threshold
    was_low = before is not None and before <= (threshold if before_threshold is None else before_threshold)
    if not was_low and after <= threshold:
        record_event(
            session,
            OutboxEvent,
            event_type="InventoryLowStock",
            aggregate_type="INVENTORY_ITEM",
            aggregate_id=item.public_id,
            payload={
                "inventory_ref": item.public_id,
                "pharmacy_ref": item.pharmacy_ref,
                "owner_user_ref": owner_user_ref,
                "medication_ref": item.medication_ref,
                "quantity": after,
                "threshold": threshold,
                "actor": actor_of(principal),
            },
        )


def create_item(
    session: Session,
    *,
    pharmacy_ref: str,
    values: dict[str, Any],
    principal: Principal,
    supply_ref: str | None = None,
) -> InventoryItem:
    quantity = values.pop("quantity")
    item = InventoryItem(pharmacy_ref=pharmacy_ref, quantity=quantity, **values)
    session.add(item)
    try:
        session.flush()
    except IntegrityError as exc:
        if is_duplicate_key(exc, "uq_pharmacy_inventory_item"):
            raise Conflict(
                "This medication is already in your inventory. Use a restock movement instead.",
                code="INVENTORY_ITEM_EXISTS",
            ) from exc
        raise
    actor = actor_of(principal)
    if quantity > 0:
        session.add(
            StockMovement(
                inventory_id=item.id,
                movement_type=INITIAL,
                quantity_delta=quantity,
                quantity_after=quantity,
                reason="Initial stock",
                reference_ref=supply_ref,
                actor_ref=actor["ref"],
                actor_role=actor["role"],
            )
        )
    _low_stock_event(
        session, item, before=None, after=quantity, owner_user_ref=principal.user_ref, principal=principal
    )
    record_event(
        session,
        OutboxEvent,
        event_type="InventoryItemCreated",
        aggregate_type="INVENTORY_ITEM",
        aggregate_id=item.public_id,
        payload={
            "inventory_ref": item.public_id,
            "pharmacy_ref": pharmacy_ref,
            "medication_ref": item.medication_ref,
            "quantity": quantity,
            "unit_price": item.unit_price,
            "actor": actor,
        },
    )
    return item


def update_item(
    session: Session, *, pharmacy_ref: str, public_id: str, changes: dict[str, Any], principal: Principal
) -> InventoryItem:
    item = get_item(session, pharmacy_ref, public_id, lock=True)
    before = {key: getattr(item, key) for key in changes}
    changed = [key for key, value in changes.items() if before[key] != value]
    for key in changed:
        setattr(item, key, changes[key])
    if changed:
        session.flush()
        record_event(
            session,
            OutboxEvent,
            event_type="InventoryItemUpdated",
            aggregate_type="INVENTORY_ITEM",
            aggregate_id=item.public_id,
            payload={
                "inventory_ref": item.public_id,
                "pharmacy_ref": pharmacy_ref,
                "medication_ref": item.medication_ref,
                # السعر ليس بيانات شخصية، وتغييره قرار تجاري يستحق التتبع بقيمتيه.
                "changes": {key: {"from": before[key], "to": changes[key]} for key in changed},
                "actor": actor_of(principal),
            },
        )
        if "low_stock_threshold" in changed:
            _low_stock_event(
                session,
                item,
                before=item.quantity,
                after=item.quantity,
                owner_user_ref=principal.user_ref,
                principal=principal,
                before_threshold=before["low_stock_threshold"],
            )
    return item


def record_movement(
    session: Session,
    *,
    pharmacy_ref: str,
    public_id: str,
    movement_type: str,
    delta: int,
    principal: Principal,
    supply_ref: str | None = None,
) -> tuple[InventoryItem, StockMovement]:
    """توريد أو تسوية من الصيدلية، بلا سبب [قرار المستخدم]."""
    item = get_item(session, pharmacy_ref, public_id)
    after = _apply_delta(session, item.id, delta)
    if after is None and delta < 0:
        raise InsufficientStock(
            "The adjustment would make the stock negative.",
            details={"quantity": item.quantity, "requested_delta": delta},
        )
    if after is None:
        raise Conflict(f"Stock cannot exceed {MAX_QUANTITY} units.", code="QUANTITY_LIMIT")
    actor = actor_of(principal)
    movement = StockMovement(
        inventory_id=item.id,
        movement_type=movement_type,
        quantity_delta=delta,
        quantity_after=after,
        reference_ref=supply_ref,
        actor_ref=actor["ref"],
        actor_role=actor["role"],
    )
    session.add(movement)
    session.flush()
    session.refresh(item)
    record_event(
        session,
        OutboxEvent,
        event_type="StockAdjusted",
        aggregate_type="INVENTORY_ITEM",
        aggregate_id=item.public_id,
        payload={
            "inventory_ref": item.public_id,
            "pharmacy_ref": pharmacy_ref,
            "medication_ref": item.medication_ref,
            "movement_type": movement_type,
            "quantity_delta": delta,
            "quantity_after": after,
            "actor": actor,
        },
    )
    _low_stock_event(
        session, item, before=after - delta, after=after, owner_user_ref=principal.user_ref, principal=principal
    )
    return item, movement


def movements_for(session: Session, item: InventoryItem, *, limit: int, offset: int) -> tuple[list[StockMovement], int]:
    total = session.scalar(
        select(func.count()).select_from(StockMovement).where(StockMovement.inventory_id == item.id)
    )
    rows = session.scalars(
        select(StockMovement)
        .where(StockMovement.inventory_id == item.id)
        .order_by(StockMovement.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), int(total or 0)


# ----------------------------------------------------------------------------- availability & quotes


# أقصى ما تعرضه صيدلية واحدة للمرضى في قائمة أدويتها.
MAX_OFFERS = 2000
_MEDICATION_PUBLIC_FIELDS = (
    "id", "brand_name", "generic_name", "strength", "dosage_form", "category", "manufacturer", "pack_size", "pack_unit", "description",
)


def offers(
    session: Session,
    *,
    pharmacy_ref: str,
    query: str | None,
    category: str | None,
    limit: int,
    offset: int,
    medication_refs: list[str] | None = None,
) -> dict[str, Any]:
    """ما تعرضه صيدلية للمرضى: أدويتها الظاهرة **المتوفرة الآن** (كميتها أكبر من صفر)، كل دواء بسعره.

    [قرار المستخدم] ما نفد لا يظهر للمريض أصلًا. والكمية نفسها لا تخرج من هنا أبدًا (UC-PAT-02).
    الأسماء والتصنيفات ملك الكتالوج، فالتصفية والترتيب يتمان بعد سؤاله عنها؛ قائمة
    صيدلية واحدة صغيرة، فلا حاجة لنسخ الأسماء إلى المخزون من أجل ذلك.
    """
    conditions = [InventoryItem.pharmacy_ref == pharmacy_ref, InventoryItem.is_available.is_(True), InventoryItem.quantity > 0]
    if medication_refs is not None:
        conditions.append(InventoryItem.medication_ref.in_(medication_refs))
    rows = session.scalars(
        select(InventoryItem)
        .where(*conditions)
        .order_by(InventoryItem.id)
        .limit(MAX_OFFERS)
    ).all()
    medications = medication_info_all([row.medication_ref for row in rows])

    listed = []
    for row in rows:
        medication = medications.get(row.medication_ref)
        # دواء عطّله الأدمن في الكتالوج لا يُعرض للمرضى ولو بقي في مخزون الصيدلية.
        if medication is None or not medication.get("is_active"):
            continue
        listed.append((medication, row))

    if query:
        needle = query.casefold()
        listed = [
            (medication, row)
            for medication, row in listed
            if needle in medication["brand_name"].casefold()
            or needle in medication["generic_name"].casefold()
            or needle in (medication.get("manufacturer") or "").casefold()
        ]
    # عدد الأدوية في كل تصنيف ضمن البحث الحالي، قبل اختيار تصنيف بعينه.
    categories: dict[str, int] = {}
    for medication, _ in listed:
        categories[medication["category"]] = categories.get(medication["category"], 0) + 1
    if category:
        listed = [(medication, row) for medication, row in listed if medication["category"] == category]

    listed.sort(key=lambda pair: (pair[0]["brand_name"].casefold(), pair[0]["strength"], pair[0]["id"]))
    currency = settings().currency
    return {
        "items": [
            {
                "medication": {field: medication.get(field) for field in _MEDICATION_PUBLIC_FIELDS},
                "unit_price": row.unit_price,
                "currency": currency,
            }
            for medication, row in listed[offset : offset + limit]
        ],
        "total": len(listed),
        "categories": categories,
    }


def quote(session: Session, *, pharmacy_ref: str, items: list[tuple[str, int]]) -> list[dict[str, Any]]:
    refs = [medication_ref for medication_ref, _ in items]
    rows = {
        row.medication_ref: row
        for row in session.scalars(
            select(InventoryItem).where(
                InventoryItem.pharmacy_ref == pharmacy_ref, InventoryItem.medication_ref.in_(refs)
            )
        ).all()
    }
    result = []
    for medication_ref, quantity in items:
        row = rows.get(medication_ref)
        offered = row is not None and row.is_available
        result.append(
            {
                "medication_id": medication_ref,
                "offered": offered,
                "in_stock": offered and row.quantity >= quantity,
                "unit_price": row.unit_price if offered else None,
                "currency": settings().currency,
            }
        )
    return result


# ----------------------------------------------------------------------------- deduction protocol


@dataclass(frozen=True, slots=True)
class DeductionLine:
    medication_ref: str
    quantity: int


def _existing(session: Session, deduction_ref: str) -> list[tuple[StockMovement, InventoryItem]]:
    return list(
        session.execute(
            select(StockMovement, InventoryItem)
            .join(InventoryItem, InventoryItem.id == StockMovement.inventory_id)
            .where(StockMovement.reference_ref == deduction_ref)
            .order_by(StockMovement.id)
        ).all()
    )


def _replay(session: Session, deduction_ref: str, pharmacy_ref: str, lines: list[DeductionLine]) -> dict[str, Any] | None:
    rows = _existing(session, deduction_ref)
    if not rows:
        return None
    dispensed = {item.medication_ref: -movement.quantity_delta for movement, item in rows if movement.movement_type == DISPENSE}
    same_request = (
        all(item.pharmacy_ref == pharmacy_ref for _, item in rows)
        and dispensed == {line.medication_ref: line.quantity for line in lines}
    )
    if not same_request:
        raise ApiError(
            "This deduction key was already used for a different request.",
            code="IDEMPOTENCY_KEY_REUSED",
            status=422,
        )
    if any(movement.movement_type == DISPENSE_REVERSAL for movement, _ in rows):
        raise Conflict("This deduction was already reversed.", code="DEDUCTION_REVERSED")
    return {
        "deduction_id": deduction_ref,
        "replayed": True,
        "items": [
            {"medication_id": item.medication_ref, "quantity": -movement.quantity_delta, "quantity_after": movement.quantity_after}
            for movement, item in rows
            if movement.movement_type == DISPENSE
        ],
    }


def deduct(
    session: Session,
    *,
    deduction_ref: str,
    pharmacy_ref: str,
    order_ref: str,
    owner_user_ref: str | None,
    lines: list[DeductionLine],
    actor: dict[str, str | None],
) -> dict[str, Any]:
    """الخصم عند الصرف (§11.2، FR-INV-07، BR-012). كله أو لا شيء.

    الترتيب بمعرّف الصف الداخلي: طلبان يخصمان نفس الدوائين بترتيب مختلف
    كانا سيقفلان الصفين بترتيب متعاكس فيحدث deadlock. الترتيب الثابت
    يلغي هذا الاحتمال من الأساس.
    """
    replay = _replay(session, deduction_ref, pharmacy_ref, lines)
    if replay is not None:
        return replay

    items = {
        row.medication_ref: row
        for row in session.scalars(
            select(InventoryItem).where(
                InventoryItem.pharmacy_ref == pharmacy_ref,
                InventoryItem.medication_ref.in_([line.medication_ref for line in lines]),
            )
        ).all()
    }
    missing = [line.medication_ref for line in lines if line.medication_ref not in items]
    if missing:
        raise InsufficientStock(
            "Some items are not in this pharmacy's inventory.",
            details={ref: "not_stocked" for ref in missing},
        )

    ordered = sorted(lines, key=lambda line: items[line.medication_ref].id)
    results: list[dict[str, Any]] = []
    shortages: dict[str, str] = {}
    for line in ordered:
        item = items[line.medication_ref]
        after = _apply_delta(session, item.id, -line.quantity)
        if after is None:
            shortages[line.medication_ref] = "insufficient"
            continue
        results.append({"item": item, "line": line, "after": after})

    if shortages:
        # الاستثناء داخل الـ transaction مقصود هنا: كل الخصومات السابقة في
        # هذه العملية يجب أن تُلغى معه (كله أو لا شيء).
        raise InsufficientStock("Not enough stock to dispense this order.", details=shortages)

    for entry in results:
        item, line, after = entry["item"], entry["line"], entry["after"]
        session.add(
            StockMovement(
                inventory_id=item.id,
                movement_type=DISPENSE,
                quantity_delta=-line.quantity,
                quantity_after=after,
                reason="Order dispensed",
                reference_ref=deduction_ref,
                order_ref=order_ref,
                actor_ref=actor["ref"],
                actor_role=actor["role"],
            )
        )
    # التكرار المتزامن بنفس المفتاح يصطدم هنا بالقيد الفريد فيُلغى بالكامل.
    session.flush()

    for entry in results:
        item, line, after = entry["item"], entry["line"], entry["after"]
        _low_stock_event(
            session, item, before=after + line.quantity, after=after, owner_user_ref=owner_user_ref, principal=None
        )
    record_event(
        session,
        OutboxEvent,
        event_type="StockDeducted",
        aggregate_type="DEDUCTION",
        aggregate_id=deduction_ref,
        payload={
            "deduction_ref": deduction_ref,
            "pharmacy_ref": pharmacy_ref,
            "order_ref": order_ref,
            "items": [
                {"medication_ref": e["line"].medication_ref, "quantity": e["line"].quantity, "quantity_after": e["after"]}
                for e in results
            ],
            "actor": actor,
        },
    )
    return {
        "deduction_id": deduction_ref,
        "replayed": False,
        "items": [
            {"medication_id": e["line"].medication_ref, "quantity": e["line"].quantity, "quantity_after": e["after"]}
            for e in sorted(results, key=lambda e: lines.index(e["line"]))
        ],
    }


def is_duplicate_deduction(exc: IntegrityError) -> bool:
    return is_duplicate_key(exc, "uq_stock_movements_reference")


def reverse(session: Session, *, deduction_ref: str, reason: str, actor: dict[str, str | None]) -> dict[str, Any]:
    """يعيد ما خصمته عملية خصم لم يكتمل طلبها (سجل القرارات «ب»). آمن للتكرار."""
    rows = _existing(session, deduction_ref)
    dispensed = [(m, i) for m, i in rows if m.movement_type == DISPENSE]
    reversed_items = {i.id for m, i in rows if m.movement_type == DISPENSE_REVERSAL}
    if not dispensed:
        return {"deduction_id": deduction_ref, "status": "NOTHING_TO_REVERSE", "items": []}
    pending = sorted([(m, i) for m, i in dispensed if i.id not in reversed_items], key=lambda pair: pair[1].id)
    if not pending:
        return {"deduction_id": deduction_ref, "status": "ALREADY_REVERSED", "items": []}

    items = []
    for movement, item in pending:
        quantity = -movement.quantity_delta
        # إعادة ما خُصم لا تخضع لسقف الكمية: هي تصحيح لا توريد جديد.
        after = _apply_delta(session, item.id, quantity, enforce_max=False)
        session.add(
            StockMovement(
                inventory_id=item.id,
                movement_type=DISPENSE_REVERSAL,
                quantity_delta=quantity,
                quantity_after=after,
                reason=reason[:255],
                reference_ref=deduction_ref,
                order_ref=movement.order_ref,
                actor_ref=actor["ref"],
                actor_role=actor["role"],
            )
        )
        items.append({"medication_id": item.medication_ref, "quantity": quantity, "quantity_after": after})
    session.flush()
    record_event(
        session,
        OutboxEvent,
        event_type="StockDeductionReversed",
        aggregate_type="DEDUCTION",
        aggregate_id=deduction_ref,
        payload={
            "deduction_ref": deduction_ref,
            "pharmacy_ref": pending[0][1].pharmacy_ref,
            "order_ref": pending[0][0].order_ref,
            "reason": reason,
            "items": items,
            "actor": actor,
        },
    )
    return {"deduction_id": deduction_ref, "status": "REVERSED", "items": items}


def _minutes(value: int):
    return literal_column(f"INTERVAL {int(value)} MINUTE")


def unreconciled_deductions(session: Session, *, after_id: int = 0, limit: int = 500) -> list[tuple[int, str]]:
    """خصومات صرف عمرها بين الحد الأدنى والأقصى ولم يُتراجع عنها، بالأقدم أولًا.

    يرجع (معرّف أول حركة، مرجع الخصم) حتى تُقرأ صفحة بعد صفحة: لا حد
    ثابت يخفي خصمًا يتيمًا خلف 200 خصم سليم.
    """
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
