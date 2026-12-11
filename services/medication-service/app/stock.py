"""[قرار المستخدم] مخزون الإدارة (المستودع): منه تأخذ الصيدليات كل ما تضيفه إلى مخزونها.

لكل دواء في الكتالوج كمية بالعلب (stock_quantity، تبدأ بـ 5000) وحد تنبيه (low_stock_threshold، 500).
الكمية لا تتغير إلا بحركة لها سجل (stock_movements):

    الأدمن:     RESTOCK زيادة، WITHDRAWAL نقص، COUNT جرد (الكمية الفعلية بدل المسجلة)
    الصيدلية:   SUPPLY حين تضيف دواءً أو تورّده، و SUPPLY_RETURN إن لم تحفظه عندها

التوريد للصيدلية يمر بقاعدتين (هنا وعند الصيدلية)، فلا يتم في عملية واحدة. لذلك ثلاث خطوات،
كما في الصرف:
    1. reserve: يُخصم هنا ويُسجَّل التوريد PENDING (كله أو لا شيء).
    2. الصيدلية تحفظ الكمية عندها بمفتاح التوريد نفسه، ثم confirm: يصير CONFIRMED.
    3. إن فشل حفظها: return_supply تعيد الكمية فورًا. وإن انقطع كل شيء بين الخطوتين، فمهمة
       settle_supplies (كل دقيقة) تسأل الصيدلية عن كل توريد بقي PENDING أكثر من دقيقتين: حفظته؟
       يُؤكَّد. لم تحفظه؟ تعود الكمية. لا ترد؟ يُسأل في الدورة التالية.

حين تنزل الكمية إلى الحد أو تحته (عبورًا، لا مع كل حركة تحته) يُكتب الحدث StockLow، فيصل الأدمن إشعار.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, literal_column, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import database, Medication, OutboxEvent, StockMovement, StockSupply
from medplat.db import is_duplicate_key
from medplat.events import record_event
from medplat.internal import InternalClient
from medplat.security import Principal, actor_of
from medplat.util import utc_now
from medplat.web import ApiError, Conflict, DependencyUnavailable, NotFound

logger = logging.getLogger(__name__)

MAX_STOCK = 10_000_000
RESTOCK, WITHDRAWAL, COUNT, SUPPLY, SUPPLY_RETURN = "RESTOCK", "WITHDRAWAL", "COUNT", "SUPPLY", "SUPPLY_RETURN"
ADMIN_MOVEMENTS = (RESTOCK, WITHDRAWAL, COUNT)
PENDING, CONFIRMED, RETURNED = "PENDING", "CONFIRMED", "RETURNED"
# توريد عمره أكثر من هذا ولم يؤكَّد: تُسأل الصيدلية عنه. الصيدلية لا تحفظ توريدًا عمره أكثر من دقيقة،
# فبعد دقيقتين لا تسابق المهمةُ حفظًا ما زال جاريًا.
SETTLE_AFTER_SECONDS = 120


class StockShortage(ApiError):
    status, code = 409, "ADMIN_STOCK_SHORTAGE"


def stock_view(medication: Medication) -> dict[str, Any]:
    return {
        "stock_quantity": medication.stock_quantity,
        "low_stock_threshold": medication.low_stock_threshold,
        "is_low_stock": medication.stock_quantity <= medication.low_stock_threshold,
    }


def movement_view(movement: StockMovement, supply: StockSupply | None) -> dict[str, Any]:
    return {
        "id": movement.public_id,
        "movement_type": movement.movement_type,
        "quantity_delta": movement.quantity_delta,
        "quantity_after": movement.quantity_after,
        "note": movement.note,
        "pharmacy": {"id": supply.pharmacy_ref, "name": supply.pharmacy_name} if supply else None,
        "actor_role": movement.actor_role,
        "created_at": movement.created_at,
    }


# ----------------------------------------------------------------------------- الكمية والتنبيه


def _apply(session: Session, medication_id: int, delta: int) -> int | None:
    """يغيّر الكمية ذريًا: الشرط داخل UPDATE نفسه، فطلبان على آخر علبة لا ينجحان معًا.
    يرجع الكمية الجديدة، أو None إن كانت ستصير سالبة أو فوق الحد الأعلى."""
    statement = update(Medication).where(Medication.id == medication_id)
    if delta < 0:
        statement = statement.where(Medication.stock_quantity >= -delta).values(stock_quantity=Medication.stock_quantity - (-delta))
    else:
        statement = statement.where(Medication.stock_quantity + delta <= MAX_STOCK).values(stock_quantity=Medication.stock_quantity + delta)
    result = session.execute(statement.execution_options(synchronize_session=False))
    if result.rowcount == 0:
        return None
    return int(session.scalar(select(Medication.stock_quantity).where(Medication.id == medication_id)))


def low_stock_event(
    session: Session, medication: Medication, *, before: int, after: int, threshold_before: int | None = None
) -> None:
    """عند عبور الحد نزولًا فقط (أو رفع الحد فوق الكمية الحالية)، لا مع كل حركة تحته."""
    threshold = medication.low_stock_threshold
    was_low = before <= (threshold if threshold_before is None else threshold_before)
    if was_low or after > threshold:
        return
    record_event(
        session,
        OutboxEvent,
        event_type="StockLow",
        aggregate_type="MEDICATION",
        aggregate_id=medication.public_id,
        payload={
            "medication_ref": medication.public_id,
            "brand_name": medication.brand_name,
            "strength": medication.strength,
            "quantity": after,
            "threshold": threshold,
        },
    )


def _movement(
    session: Session,
    medication: Medication,
    movement_type: str,
    delta: int,
    after: int,
    *,
    actor: dict[str, str | None],
    note: str | None = None,
    supply: StockSupply | None = None,
) -> StockMovement:
    movement = StockMovement(
        medication_id=medication.id,
        movement_type=movement_type,
        quantity_delta=delta,
        quantity_after=after,
        supply_id=supply.id if supply else None,
        note=note,
        actor_ref=actor["ref"],
        actor_role=actor["role"] or "SYSTEM",
    )
    session.add(movement)
    return movement


def record_initial(session: Session, medication: Medication, quantity: int, *, actor: dict[str, str | None]) -> None:
    """الكمية الأولى عند إضافة الدواء: حركة زيادة من صفر، فيبدأ السجل منها."""
    _movement(session, medication, RESTOCK, quantity, quantity, actor=actor, note="الكمية الأولى عند إضافة الدواء")


def _medication(session: Session, public_id: str, *, lock: bool = False) -> Medication:
    statement = select(Medication).where(Medication.public_id == public_id)
    if lock:
        statement = statement.with_for_update()
    medication = session.scalar(statement)
    if medication is None:
        raise NotFound("Medication not found.", code="MEDICATION_NOT_FOUND")
    return medication


# ----------------------------------------------------------------------------- الأدمن


def admin_move(public_id: str, *, movement_type: str, quantity: int, note: str | None, principal: Principal) -> tuple[str, dict[str, Any]]:
    """زيادة أو نقص بكمية، أو جرد: quantity هي الكمية الفعلية الموجودة الآن."""
    with database.transaction() as session:
        medication = _medication(session, public_id, lock=True)
        before = medication.stock_quantity
        if movement_type == RESTOCK:
            delta = quantity
        elif movement_type == WITHDRAWAL:
            delta = -quantity
        else:
            delta = quantity - before
            if delta == 0:
                raise Conflict("The counted quantity equals the recorded quantity.", code="STOCK_UNCHANGED")
        after = _apply(session, medication.id, delta)
        if after is None:
            if delta < 0:
                raise StockShortage(
                    "Not enough stock to remove this quantity.", details={"quantity": f"Available: {before}", "available": before}
                )
            raise Conflict(f"Stock cannot exceed {MAX_STOCK} boxes.", code="QUANTITY_LIMIT")
        session.refresh(medication)
        movement = _movement(session, medication, movement_type, delta, after, actor=actor_of(principal), note=note)
        session.flush()
        record_event(
            session,
            OutboxEvent,
            event_type="StockAdjusted",
            aggregate_type="MEDICATION",
            aggregate_id=medication.public_id,
            payload={
                "medication_ref": medication.public_id,
                "movement_type": movement_type,
                "quantity_delta": delta,
                "quantity_after": after,
                "actor": actor_of(principal),
            },
        )
        low_stock_event(session, medication, before=before, after=after)
        session.refresh(movement)
        return medication.public_id, movement_view(movement, None)


def threshold_changed(session: Session, medication: Medication, *, before: int) -> None:
    """رفع الحد فوق الكمية الحالية عبورٌ أيضًا: صار الدواء منخفضًا بلا حركة."""
    low_stock_event(session, medication, before=medication.stock_quantity, after=medication.stock_quantity, threshold_before=before)


def movements(public_id: str, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
    with database.transaction() as session:
        medication = _medication(session, public_id)
        total = session.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.medication_id == medication.id)) or 0
        rows = session.execute(
            select(StockMovement, StockSupply)
            .outerjoin(StockSupply, StockSupply.id == StockMovement.supply_id)
            .where(StockMovement.medication_id == medication.id)
            .order_by(StockMovement.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return [movement_view(movement, supply) for movement, supply in rows], int(total)


# ----------------------------------------------------------------------------- التوريد للصيدليات


@dataclass(frozen=True, slots=True)
class SupplyLine:
    medication_ref: str
    quantity: int


def _supply_result(session: Session, supply: StockSupply) -> dict[str, Any]:
    rows = session.execute(
        select(StockMovement, Medication.public_id)
        .join(Medication, Medication.id == StockMovement.medication_id)
        .where(StockMovement.supply_id == supply.id, StockMovement.movement_type == SUPPLY)
        .order_by(StockMovement.id)
    ).all()
    return {
        "supply_id": supply.public_id,
        "status": supply.status,
        "items": [{"medication_id": ref, "quantity": -m.quantity_delta, "quantity_after": m.quantity_after} for m, ref in rows],
    }


def reserve(*, supply_ref: str, pharmacy_ref: str, pharmacy_name: str, lines: list[SupplyLine]) -> tuple[dict[str, Any], bool]:
    """الخطوة 1: يخصم كل الأسطر أو لا شيء، ويسجّل التوريد PENDING. يرجع (النتيجة، هل هو تكرار).

    التكرار بالمفتاح نفسه (إعادة محاولة بعد انقطاع) يرجع النتيجة الأولى بلا خصم ثانٍ.
    """
    def attempt() -> tuple[dict[str, Any], bool]:
        with database.transaction() as session:
            existing = session.scalar(select(StockSupply).where(StockSupply.public_id == supply_ref))
            if existing is not None:
                if existing.pharmacy_ref != pharmacy_ref:
                    raise ApiError("This supply key belongs to another pharmacy.", code="IDEMPOTENCY_KEY_REUSED", status=422)
                return _supply_result(session, existing), True

            medications = {
                m.public_id: m
                for m in session.scalars(select(Medication).where(Medication.public_id.in_([line.medication_ref for line in lines]))).all()
            }
            inactive = {line.medication_ref: "not_in_catalog" for line in lines if line.medication_ref not in medications or not medications[line.medication_ref].is_active}
            if inactive:
                raise StockShortage("Some medications are not in the active catalog.", details=inactive)

            supply = StockSupply(public_id=supply_ref, pharmacy_ref=pharmacy_ref, pharmacy_name=pharmacy_name[:150])
            session.add(supply)
            session.flush()

            # الترتيب بالمعرّف: توريدان متزامنان بالأدوية نفسها يقفلان الصفوف بالترتيب نفسه، فلا deadlock.
            ordered = sorted(lines, key=lambda line: medications[line.medication_ref].id)
            applied: list[tuple[Medication, SupplyLine, int, int]] = []
            shortages: dict[str, int] = {}
            for line in ordered:
                medication = medications[line.medication_ref]
                before = int(session.scalar(select(Medication.stock_quantity).where(Medication.id == medication.id)))
                after = _apply(session, medication.id, -line.quantity)
                if after is None:
                    shortages[line.medication_ref] = before
                    continue
                applied.append((medication, line, before, after))
            if shortages:
                # الاستثناء داخل الـ transaction: كل ما خُصم قبله يُلغى معه (كله أو لا شيء).
                raise StockShortage("The administration stock is not enough for this supply.", details={"available": shortages})

            actor = {"ref": None, "role": "PHARMACY"}
            for medication, line, before, after in applied:
                session.refresh(medication)
                _movement(session, medication, SUPPLY, -line.quantity, after, actor=actor, supply=supply)
            session.flush()
            for medication, line, before, after in applied:
                low_stock_event(session, medication, before=before, after=after)
            return _supply_result(session, supply), False

    try:
        return attempt()
    except IntegrityError as exc:
        if not is_duplicate_key(exc, "uq_stock_supplies_public_id"):
            raise
        # طلب متزامن بالمفتاح نفسه سبقنا والتزم: نرجع نتيجته.
        return attempt()


def confirm(supply_ref: str) -> dict[str, Any]:
    """الخطوة 2: الصيدلية حفظت الكمية عندها."""
    with database.transaction() as session:
        supply = session.scalar(select(StockSupply).where(StockSupply.public_id == supply_ref).with_for_update())
        if supply is None:
            raise NotFound("Supply not found.", code="SUPPLY_NOT_FOUND")
        if supply.status == RETURNED:
            raise Conflict("This supply was already returned to the stock.", code="SUPPLY_RETURNED")
        if supply.status == PENDING:
            supply.status, supply.settled_at = CONFIRMED, utc_now()
        return {"supply_id": supply.public_id, "status": supply.status}


def return_supply(supply_ref: str, *, reason: str) -> dict[str, Any]:
    """يعيد كمية توريد لم تحفظه الصيدلية. آمن للتكرار؛ التوريد المؤكَّد لا يُعاد."""
    with database.transaction() as session:
        supply = session.scalar(select(StockSupply).where(StockSupply.public_id == supply_ref).with_for_update())
        if supply is None:
            return {"supply_id": supply_ref, "status": "NOTHING_TO_RETURN"}
        if supply.status != PENDING:
            return {"supply_id": supply.public_id, "status": supply.status}
        rows = session.execute(
            select(StockMovement, Medication)
            .join(Medication, Medication.id == StockMovement.medication_id)
            .where(StockMovement.supply_id == supply.id, StockMovement.movement_type == SUPPLY)
            .order_by(Medication.id)
        ).all()
        actor = {"ref": None, "role": "SYSTEM"}
        for movement, medication in rows:
            quantity = -movement.quantity_delta
            # إعادة ما خُصم تصحيح لا توريد جديد: لا يخضع للحد الأعلى.
            session.execute(
                update(Medication).where(Medication.id == medication.id).values(stock_quantity=Medication.stock_quantity + quantity)
                .execution_options(synchronize_session=False)
            )
            after = int(session.scalar(select(Medication.stock_quantity).where(Medication.id == medication.id)))
            _movement(session, medication, SUPPLY_RETURN, quantity, after, actor=actor, note=reason[:255], supply=supply)
        supply.status, supply.settled_at = RETURNED, utc_now()
        return {"supply_id": supply.public_id, "status": RETURNED}


def settle_supplies() -> int:
    """المهمة الدورية: كل توريد بقي PENDING أكثر من دقيقتين يُحسم بسؤال صيدليته."""
    with database.transaction() as session:
        pending = session.scalars(
            select(StockSupply.public_id)
            .where(
                StockSupply.status == PENDING,
                StockSupply.created_at < func.date_sub(func.utc_timestamp(6), literal_column(f"INTERVAL {SETTLE_AFTER_SECONDS} SECOND")),
            )
            .order_by(StockSupply.id)
            .limit(200)
        ).all()
    if not pending:
        return 0
    try:
        response = InternalClient("pharmacy").post("/internal/v1/inventory/supplies/status", json={"refs": list(pending)})
    except DependencyUnavailable:
        logger.warning("pharmacy-service unavailable; %d supplies stay pending.", len(pending))
        return 0
    if not response.ok:
        logger.error("Supply status check rejected: %s", response.body)
        return 0
    states = response.data.get("items", {})
    settled = 0
    for ref in pending:
        committed = states.get(ref, {}).get("committed")
        try:
            if committed is True:
                confirm(ref)
            elif committed is False:
                return_supply(ref, reason="The pharmacy did not save this supply")
                logger.warning("Returned unsaved supply %s", ref)
            else:
                continue
            settled += 1
        except Exception:
            logger.exception("Settling supply %s failed", ref)
    return settled
