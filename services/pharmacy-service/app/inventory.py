"""المخزون: واجهات الصيدلية لمخزونها، وواجهات order-service للتسعير والخصم.

كان خدمة مستقلة (inventory-service) ثم دُمج في pharmacy-service [قرار المستخدم]. المسارات
بقيت كما هي، والبحث القريب وأدوية الصيدلية للمريض (app/routes.py) يقرآن المخزون مباشرة.

الصيدلية (الـ tenant من الـ token، BR-010):
    GET   /api/v1/inventory                       مخزوني (بحث بالاسم، بالتصنيف، منخفض المخزون)   FR-INV-01/05
                                                  with_alternatives=true مع q: وبدائل ما يطابقه في مخزوني [قرار المستخدم]
    POST  /api/v1/inventory                       إضافة دواء للمخزون                    FR-INV-01/02/03
    POST  /api/v1/inventory/bulk                  عدة أدوية دفعة واحدة، كلها أو لا شيء   [إضافة]
    GET   /api/v1/inventory/<id>                  عنصر
    PATCH /api/v1/inventory/<id>                  السعر، التوفر، حد المخزون المنخفض    FR-INV-03/04/05
    POST  /api/v1/inventory/<id>/movements        توريد أو تسوية، بلا سبب               FR-INV-02/06
    GET   /api/v1/inventory/<id>/movements        سجل الحركات                           FR-INV-10

داخلية لـ order-service (X-Internal-Token):
    POST  /internal/v1/quotes                     السعر والتوفر لطلب قيد الإنشاء
    POST  /internal/v1/deductions                 الخصم عند الصرف (Idempotency-Key)      FR-INV-07/08
    POST  /internal/v1/deductions/<id>/reverse    التراجع عن خصم لم يكتمل طلبه           (القرارات «ب»)

داخلية لـ medication-service:
    POST  /internal/v1/inventory/supplies/status  هل حُفظ هنا ما أُخذ من مخزون الإدارة؟  [قرار المستخدم]
    POST  /internal/v1/inventory/availability     هل الدواء متوفر في صيدلية معتمدة؟ (طلبات الإدارة)

الكمية لا تُعدَّل بـ PATCH أبدًا: كل تغيير فيها حركة لها سجل.
[قرار المستخدم] وكل زيادة فيها (صنف جديد بكمية، أو توريد) تُؤخذ من مخزون الإدارة (stock.from_admin_stock).
"""

from __future__ import annotations

from decimal import Decimal

from flask import Blueprint, request
from sqlalchemy.exc import IntegrityError

from app import pharmacies, stock
from app.config import settings
from app.models import ACTIVE, ADJUSTMENT, database, RESTOCK
from medplat.web import Conflict, created, Forbidden, ok, page, ValidationFailed
from medplat.internal import InternalClient, require_internal
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params

owner = Blueprint("inventory", __name__, url_prefix="/api/v1/inventory")
internal = Blueprint("inventory_internal", __name__, url_prefix="/internal/v1")

_MAX_PRICE = Decimal("99999.99")
_ITEM_FIELDS = ("medication_id", "quantity", "unit_price", "low_stock_threshold", "is_available")
_BULK_MAX = 50


def _tenant_pharmacy():
    """صيدلية صاحب الـ token، ويجب أن تكون معتمدة. نفس رموز الخطأ التي تعرفها الواجهة."""
    with database.transaction() as session:
        pharmacy = pharmacies.by_owner(session, current_principal().user_ref)
    if pharmacy is None:
        raise Forbidden("Complete your pharmacy profile first.", code="PHARMACY_PROFILE_REQUIRED")
    if pharmacy.status != ACTIVE:
        raise Forbidden(
            "The pharmacy is not active. It must be approved by an administrator.",
            code="PHARMACY_NOT_ACTIVE",
            details={"status": pharmacy.status},
        )
    return pharmacy


def _tenant() -> str:
    return _tenant_pharmacy().public_id


def _shortage_details(exc: stock.AdminStockShortage, index_of: dict[str, str]) -> stock.AdminStockShortage:
    """تفاصيل نقص مخزون الإدارة باسم حقل كل سطر في الطلب: «المتوفر لدى الإدارة: N»."""
    available = exc.details.get("available") or {}
    details = {index_of.get(ref, "quantity"): f"Administration stock available: {count}" for ref, count in available.items()}
    # سطر واحد (إضافة دواء أو توريده): المتوفر رقمًا. عدة أسطر: لكل دواء رقمه.
    details["available"] = next(iter(available.values())) if len(index_of) == 1 and len(available) == 1 else available
    return stock.AdminStockShortage(exc.message, details=details)


def _lines(fields: Fields, *, max_items: int = 20) -> list[tuple[str, int]]:
    lines: list[tuple[str, int]] = []
    seen: set[str] = set()
    for index, raw in enumerate(fields.items("items", max_items=max_items)):
        child = fields.nested(f"items[{index}]", raw, allowed=("medication_id", "quantity"))
        if child is None:
            continue
        medication = child.uuid("medication_id")
        quantity = child.integer("quantity", minimum=1, maximum=1000)
        fields.absorb(child)
        if medication and medication in seen:
            fields.errors[f"items[{index}].medication_id"] = "Duplicate medication in items."
        elif medication and quantity:
            seen.add(medication)
            lines.append((medication, quantity))
    return lines


# ----------------------------------------------------------------------------- الصيدلية


@owner.get("")
@require_auth("PHARMACY")
def list_inventory():
    fields = Fields(request.args, allowed=("q", "category", "low_stock", "with_alternatives", "limit", "offset"))
    query = fields.string("q", required=False, max_len=100)
    category = fields.string("category", required=False, max_len=24)
    low_stock = fields.boolean("low_stock", required=False, default=False)
    with_alternatives = fields.boolean("with_alternatives", required=False, default=False)
    fields.raise_if_invalid()
    limit, offset = page_params()
    pharmacy_ref = _tenant()

    medication_refs = None
    if query or category:
        # الأسماء والتصنيفات ملك الكتالوج: نسأله عن المعرّفات المطابقة ثم نصفّي بها.
        criteria = {key: value for key, value in (("q", query), ("category", category.upper() if category else None)) if value}
        response = InternalClient("medication").post("/internal/v1/medications/search-ids", json=criteria)
        medication_refs = response.data.get("ids", []) if response.ok else []

    with database.transaction() as session:
        rows, total = stock.list_items(
            session, pharmacy_ref, medication_refs=medication_refs, low_stock=bool(low_stock), limit=limit, offset=offset
        )
    medications = stock.medication_info([row.medication_ref for row in rows])
    views = [stock.item_view(row, medications) for row in rows]
    extra = {"alternatives": _alternatives_in_stock(pharmacy_ref, query, {v["medication_id"] for v in views})} if with_alternatives and query else None
    return page(views, total=total, limit=limit, offset=offset, extra_meta=extra)


def _alternatives_in_stock(pharmacy_ref: str, query: str, shown: set[str]) -> list[dict]:
    """[قرار المستخدم] بدائل ما بحث عنه الصيدلي (نفس التركيبة) الموجودة في مخزونه.

    [{"medication": الدواء المطابق للنص، "items": بدائله في المخزون}] لحتى خمسة أدوية مطابقة، بلا ما
    في النتيجة نفسها، وكل بديل مرة واحدة. تعذّر الكتالوج لا يُفشل البحث: القائمة فارغة.
    """
    response = InternalClient("medication").post("/internal/v1/medications/alternatives", json={"q": query})
    if not response.ok:
        return []
    groups = response.data.get("items", [])
    refs = list(dict.fromkeys(a["id"] for group in groups for a in group["alternatives"]))
    if not refs:
        return []
    with database.transaction() as session:
        rows, _ = stock.list_items(session, pharmacy_ref, medication_refs=refs, low_stock=False, limit=200, offset=0)
    medications = stock.medication_info([row.medication_ref for row in rows])
    by_ref = {row.medication_ref: stock.item_view(row, medications) for row in rows}
    seen = set(shown)
    result = []
    for group in groups:
        items = [by_ref[a["id"]] for a in group["alternatives"] if a["id"] in by_ref and a["id"] not in seen]
        seen.update(item["medication_id"] for item in items)
        if items:
            result.append({"medication": group["medication"], "items": items})
    return result


def _new_item(fields: Fields) -> dict:
    """حقول صنف جديد في المخزون (للإضافة المفردة والجماعية)."""
    return {
        "medication_ref": fields.uuid("medication_id"),
        "quantity": fields.integer("quantity", minimum=0, maximum=stock.MAX_QUANTITY),
        "unit_price": fields.decimal("unit_price", minimum=Decimal("0"), maximum=_MAX_PRICE),
        "low_stock_threshold": fields.integer(
            "low_stock_threshold", required=False, minimum=0, maximum=100_000,
            default=settings().default_low_stock_threshold,
        ),
        "is_available": fields.boolean("is_available", required=False, default=True),
    }


def _inactive(batch: list[dict], medications: dict, field: str) -> dict[str, str]:
    """الأدوية غير الموجودة في الكتالوج الفعّال، باسم حقلها في الطلب."""
    return {
        field.format(index=index): "Medication is not in the active catalog."
        for index, values in enumerate(batch)
        if not medications.get(values["medication_ref"], {}).get("is_active")
    }


@owner.post("")
@require_auth("PHARMACY")
def create_item():
    principal = current_principal()
    fields = Fields(json_body(), allowed=_ITEM_FIELDS)
    values = _new_item(fields)
    fields.raise_if_invalid()
    pharmacy_ref = _tenant()

    medications = stock.medication_info([values["medication_ref"]], strict=True)
    inactive = _inactive([values], medications, "medication_id")
    if inactive:
        raise ValidationFailed("Request validation failed.", details=inactive)
    _not_stocked_yet(pharmacy_ref, [values["medication_ref"]], "medication_id")

    pharmacy = _tenant_pharmacy()
    try:
        with stock.from_admin_stock(pharmacy_ref, pharmacy.name, [(values["medication_ref"], values["quantity"])]) as supply_ref:
            with database.transaction() as session:
                item = stock.create_item(session, pharmacy_ref=pharmacy_ref, values=values, principal=principal, supply_ref=supply_ref)
                session.refresh(item)
                view = stock.item_view(item, medications)
    except stock.AdminStockShortage as exc:
        raise _shortage_details(exc, {values["medication_ref"]: "quantity"}) from exc
    return created(view)


def _not_stocked_yet(pharmacy_ref: str, refs: list[str], field: str) -> None:
    """صنف موجود أصلًا: يُرفض قبل أن يُؤخذ شيء من مخزون الإدارة."""
    with database.transaction() as session:
        rows, _ = stock.list_items(session, pharmacy_ref, medication_refs=refs, low_stock=False, limit=len(refs), offset=0)
    existing = {row.medication_ref for row in rows}
    if existing:
        raise Conflict(
            "This medication is already in your inventory. Use a restock movement instead.",
            code="INVENTORY_ITEM_EXISTS",
            details={field.format(index=index): "Already in your inventory." for index, ref in enumerate(refs) if ref in existing},
        )


@owner.post("/bulk")
@require_auth("PHARMACY")
def create_items():
    """[إضافة، قرار المستخدم] نافذة «إضافة أدوية»: يختار الصيدلي تصنيفًا ويعلّم عدة أدوية، لكل
    منها كمية وسعر. كلها في transaction واحدة: إن فشل صنف لا يُضاف شيء، ويُقال أيّها."""
    principal = current_principal()
    fields = Fields(json_body(), allowed=("items",))
    batch = []
    for index, raw in enumerate(fields.items("items", max_items=_BULK_MAX)):
        child = fields.nested(f"items[{index}]", raw, allowed=_ITEM_FIELDS)
        if child is not None:
            batch.append(_new_item(child))
            fields.absorb(child)
    refs = [values["medication_ref"] for values in batch]
    for index, ref in enumerate(refs):
        if ref and refs.count(ref) > 1:
            fields.errors.setdefault(f"items[{index}].medication_id", "Listed more than once.")
    fields.raise_if_invalid()
    pharmacy_ref = _tenant()

    medications = stock.medication_info(refs, strict=True)
    inactive = _inactive(batch, medications, "items[{index}].medication_id")
    if inactive:
        raise ValidationFailed("Request validation failed.", details=inactive)
    _not_stocked_yet(pharmacy_ref, refs, "items[{index}].medication_id")

    pharmacy = _tenant_pharmacy()
    lines = [(values["medication_ref"], values["quantity"]) for values in batch]
    try:
        with stock.from_admin_stock(pharmacy_ref, pharmacy.name, lines) as supply_ref:
            with database.transaction() as session:
                items = []
                for index, values in enumerate(batch):
                    try:
                        items.append(
                            stock.create_item(session, pharmacy_ref=pharmacy_ref, values=values, principal=principal, supply_ref=supply_ref)
                        )
                    except Conflict as exc:
                        raise Conflict(exc.message, code=exc.code, details={f"items[{index}].medication_id": "Already in your inventory."}) from exc
                for item in items:
                    session.refresh(item)
                views = [stock.item_view(item, medications) for item in items]
    except stock.AdminStockShortage as exc:
        raise _shortage_details(exc, {ref: f"items[{index}].quantity" for index, ref in enumerate(refs)}) from exc
    return created({"items": views})


@owner.get("/<uuid:item_id>")
@require_auth("PHARMACY")
def get_item(item_id):
    pharmacy_ref = _tenant()
    with database.transaction() as session:
        item = stock.get_item(session, pharmacy_ref, str(item_id))
    return ok(stock.item_view(item, stock.medication_info([item.medication_ref])))


@owner.patch("/<uuid:item_id>")
@require_auth("PHARMACY")
def update_item(item_id):
    principal = current_principal()
    body = json_body()
    fields = Fields(body, allowed=("unit_price", "low_stock_threshold", "is_available"))
    values = {
        "unit_price": fields.decimal("unit_price", required=False, minimum=Decimal("0"), maximum=_MAX_PRICE),
        "low_stock_threshold": fields.integer("low_stock_threshold", required=False, minimum=0, maximum=100_000),
        "is_available": fields.boolean("is_available", required=False),
    }
    if "quantity" in body:
        fields.errors["quantity"] = "Quantity changes only through stock movements."
    fields.raise_if_invalid()
    changes = {key: value for key, value in values.items() if key in body and value is not None}
    if not changes:
        raise ValidationFailed("Request validation failed.", details={"body": "No changes supplied."})
    pharmacy_ref = _tenant()
    with database.transaction() as session:
        item = stock.update_item(session, pharmacy_ref=pharmacy_ref, public_id=str(item_id), changes=changes, principal=principal)
        session.refresh(item)
    return ok(stock.item_view(item, stock.medication_info([item.medication_ref])))


@owner.post("/<uuid:item_id>/movements")
@require_auth("PHARMACY")
def add_movement(item_id):
    principal = current_principal()
    body = json_body()
    # [قرار المستخدم] لا سبب لأي حركة: التوريد زيادة وصلت، والتسوية (جرد، تالف، منتهي الصلاحية)
    # تصحيح بالزيادة أو النقص. النوع والكمية والوقت ومن سجّلها تبقى في السجل.
    fields = Fields(body, allowed=("movement_type", "quantity_delta"))
    movement_type = fields.choice("movement_type", (RESTOCK, ADJUSTMENT))
    delta = fields.integer("quantity_delta", minimum=-stock.MAX_QUANTITY, maximum=stock.MAX_QUANTITY)
    if delta == 0:
        fields.errors["quantity_delta"] = "Must not be zero."
    if movement_type == RESTOCK and delta is not None and delta < 0:
        fields.errors["quantity_delta"] = "A restock must add stock. Use an ADJUSTMENT to remove."
    fields.raise_if_invalid()
    pharmacy = _tenant_pharmacy()
    pharmacy_ref = pharmacy.public_id
    with database.transaction() as session:
        current = stock.get_item(session, pharmacy_ref, str(item_id))
    # [قرار المستخدم] التوريد يُؤخذ من مخزون الإدارة؛ التسوية (جرد، تالف، منتهي) لا تمسه.
    lines = [(current.medication_ref, delta)] if movement_type == RESTOCK else []
    try:
        with stock.from_admin_stock(pharmacy_ref, pharmacy.name, lines) as supply_ref:
            with database.transaction() as session:
                item, movement = stock.record_movement(
                    session,
                    pharmacy_ref=pharmacy_ref,
                    public_id=str(item_id),
                    movement_type=movement_type,
                    delta=delta,
                    principal=principal,
                    supply_ref=supply_ref,
                )
                result = {"movement": stock.movement_view(movement), "item": stock.item_view(item, {})}
    except stock.AdminStockShortage as exc:
        raise _shortage_details(exc, {current.medication_ref: "quantity_delta"}) from exc
    result["item"]["medication"] = stock.medication_info([item.medication_ref]).get(item.medication_ref)
    return created(result)


@owner.get("/<uuid:item_id>/movements")
@require_auth("PHARMACY")
def list_movements(item_id):
    Fields(request.args, allowed=("limit", "offset")).raise_if_invalid()
    limit, offset = page_params()
    pharmacy_ref = _tenant()
    with database.transaction() as session:
        item = stock.get_item(session, pharmacy_ref, str(item_id))
        rows, total = stock.movements_for(session, item, limit=limit, offset=offset)
        return page([stock.movement_view(m) for m in rows], total=total, limit=limit, offset=offset)


# ----------------------------------------------------------------------------- medication-service

supplies_internal = Blueprint("inventory_supplies_internal", __name__, url_prefix="/internal/v1/inventory")


@supplies_internal.post("/supplies/status")
@require_internal
def supplies_status():
    """[قرار المستخدم] مهمة medication-service: هل حُفظ هنا ما أُخذ من مخزون الإدارة بكل مفتاح؟"""
    fields = Fields(json_body(), allowed=("refs",))
    refs: list[str] = []
    for index, raw in enumerate(fields.items("refs", max_items=200)):
        child = Fields({"ref": raw}, prefix=f"refs[{index}].")
        value = child.uuid("ref")
        fields.absorb(child)
        if value:
            refs.append(value)
    fields.raise_if_invalid()
    with database.transaction() as session:
        return ok({"items": stock.supplies_status(session, refs)})


@supplies_internal.post("/availability")
@require_internal
def availability_anywhere():
    """[قرار المستخدم] طلبات الإدارة: في أي صيدليات معتمدة يتوفر الدواء الآن؟ (حتى 3 أسماء)"""
    fields = Fields(json_body(), allowed=("medication_id",))
    medication_ref = fields.uuid("medication_id")
    fields.raise_if_invalid()
    with database.transaction() as session:
        names = stock.available_at(session, medication_ref, limit=3)
    return ok({"available": bool(names), "pharmacies": names})


# ----------------------------------------------------------------------------- order-service


@internal.post("/quotes")
@require_internal
def quotes():
    fields = Fields(json_body(), allowed=("pharmacy_id", "items"))
    pharmacy_ref = fields.uuid("pharmacy_id")
    lines = _lines(fields)
    fields.raise_if_invalid()
    with database.transaction() as session:
        return ok({"items": stock.quote(session, pharmacy_ref=pharmacy_ref, items=lines)})


@internal.post("/deductions")
@require_internal
def deduct():
    headers = Fields({"Idempotency-Key": request.headers.get("Idempotency-Key")})
    deduction_ref = headers.uuid("Idempotency-Key")
    fields = Fields(json_body(), allowed=("pharmacy_id", "order_id", "owner_user_ref", "actor_ref", "items"))
    fields.errors.update(headers.errors)
    pharmacy_ref = fields.uuid("pharmacy_id")
    order_ref = fields.uuid("order_id")
    owner_user_ref = fields.uuid("owner_user_ref", required=False)
    actor_ref = fields.uuid("actor_ref", required=False)
    lines = [stock.DeductionLine(ref, qty) for ref, qty in _lines(fields)]
    fields.raise_if_invalid()
    actor = {"ref": actor_ref, "role": "PHARMACY" if actor_ref else "SYSTEM"}

    def attempt():
        with database.transaction() as session:
            return stock.deduct(
                session,
                deduction_ref=deduction_ref,
                pharmacy_ref=pharmacy_ref,
                order_ref=order_ref,
                owner_user_ref=owner_user_ref,
                lines=lines,
                actor=actor,
            )

    try:
        result = attempt()
    except IntegrityError as exc:
        if not stock.is_duplicate_deduction(exc):
            raise
        # طلب متزامن بنفس المفتاح سبقنا والتزم: الإعادة ترجع نتيجته.
        result = attempt()
    return ok(result) if result["replayed"] else created(result)


@internal.post("/deductions/<uuid:deduction_id>/reverse")
@require_internal
def reverse(deduction_id):
    fields = Fields(json_body(), allowed=("reason",))
    reason = fields.string("reason", max_len=255)
    fields.raise_if_invalid()

    def attempt():
        with database.transaction() as session:
            return stock.reverse(session, deduction_ref=str(deduction_id), reason=reason, actor={"ref": None, "role": "SYSTEM"})

    try:
        return ok(attempt())
    except IntegrityError as exc:
        if not stock.is_duplicate_deduction(exc):
            raise
        return ok(attempt())
