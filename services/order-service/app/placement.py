"""إنشاء الطلب (UC-ORD-01): التحقق من الخدمات الأخرى ثم الحفظ في transaction واحدة.

الترتيب مقصود:
1. إعادة الطلب بنفس المفتاح تُرجع الطلب الأصلي قبل أي استدعاء خارجي،
   فلا يفشل retry لمجرد أن خدمة أخرى تعطلت بعد الطلب الأول.
2. الاستدعاءات الخارجية (المريض، الصيدلية، الكتالوج، المخزون) خارج أي
   transaction: لا قفل في MySQL ينتظر شبكة.
3. الحفظ: الطلب وعناصره وسجله وحدث outbox معًا أو لا شيء (FR-ORD-16).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import IntegrityError

from app import orders
from app.models import database, Order
from medplat.db import is_duplicate_key
from medplat.web import ApiError, Conflict, ValidationFailed
from medplat.internal import InternalClient
from medplat.security import Principal


@dataclass(frozen=True, slots=True)
class PlacementResult:
    order: Order
    replayed: bool


def _unavailable(message: str, details: dict[str, str]) -> ApiError:
    return ApiError(message, code="ORDER_ITEMS_UNAVAILABLE", status=422, details=details)


def _patient_name(principal: Principal) -> str:
    response = InternalClient("auth").get(f"/internal/v1/patients/by-user/{principal.user_ref}")
    if response.status == 404:
        raise Conflict("Complete your patient profile before ordering.", code="PATIENT_PROFILE_REQUIRED")
    if not response.ok:
        raise ApiError("Patient profile could not be verified.", code="SERVICE_UNAVAILABLE", status=503)
    return response.data["full_name"]


def _pharmacy(pharmacy_ref: str) -> dict[str, Any]:
    response = InternalClient("pharmacy").post("/internal/v1/pharmacies/lookup", json={"ids": [pharmacy_ref]})
    items = response.data.get("items", []) if response.ok else []
    pharmacy = items[0] if items else None
    if pharmacy is None or pharmacy["status"] != "ACTIVE":
        raise _unavailable("This pharmacy is not accepting orders.", {"pharmacy_id": "Pharmacy is not available."})
    return pharmacy


def _medications(lines: list[tuple[str, int]]) -> dict[str, dict[str, Any]]:
    response = InternalClient("medication").post(
        "/internal/v1/medications/lookup", json={"ids": [ref for ref, _ in lines]}
    )
    found = {item["id"]: item for item in (response.data.get("items", []) if response.ok else [])}
    problems = {
        f"items[{index}].medication_id": "Medication is not available."
        for index, (ref, _) in enumerate(lines)
        if ref not in found or not found[ref]["is_active"]
    }
    if problems:
        raise _unavailable("Some medications are not available.", problems)
    return found


def _quote(pharmacy_ref: str, lines: list[tuple[str, int]]) -> list[dict[str, Any]]:
    response = InternalClient("pharmacy").post(
        "/internal/v1/quotes",
        json={"pharmacy_id": pharmacy_ref, "items": [{"medication_id": r, "quantity": q} for r, q in lines]},
    )
    if not response.ok:
        if 400 <= response.status < 500:
            # pharmacy-service رفضت المدخلات نفسها (سطور أكثر من حدها مثلًا): خطأ تحقق لا انقطاع.
            raise ApiError(
                "The order items could not be priced.",
                code="VALIDATION_ERROR",
                status=422,
                details=(response.body.get("error") or {}).get("details") or {"items": "Invalid items."},
            )
        raise ApiError("Prices could not be retrieved.", code="SERVICE_UNAVAILABLE", status=503)
    quotes = response.data["items"]
    not_offered = {
        f"items[{i}].medication_id": "This pharmacy does not offer this medication."
        for i, q in enumerate(quotes)
        if not q["offered"]
    }
    if not_offered:
        raise _unavailable("Some medications are not offered by this pharmacy.", not_offered)
    short = {f"items[{i}].quantity": "Not enough stock right now." for i, q in enumerate(quotes) if not q["in_stock"]}
    if short:
        # لا حجز للمخزون عند الطلب (BR-012)، لكن طلب ما لا يوجد أصلًا يُرفض مبكرًا.
        raise ApiError("Not enough stock for some items.", code="INSUFFICIENT_STOCK", status=409, details=short)
    return quotes


def place(
    *,
    principal: Principal,
    idempotency_key: str,
    pharmacy_ref: str,
    lines: list[tuple[str, int]],
    note: str | None,
) -> PlacementResult:
    fingerprint = orders.request_hash(pharmacy_ref, lines, note)

    with database.transaction() as session:
        existing = orders.find_by_key(session, principal.user_ref, idempotency_key)
        if existing is not None:
            orders.ensure_same_request(existing, fingerprint)
            return PlacementResult(existing, replayed=True)

    patient_name = _patient_name(principal)
    pharmacy = _pharmacy(pharmacy_ref)
    medications = _medications(lines)
    quotes = _quote(pharmacy_ref, lines)
    currencies = {q["currency"] for q in quotes}
    if len(currencies) != 1:  # pragma: no cover — عملة واحدة للمنصة حاليًا
        raise ValidationFailed("Request validation failed.", details={"items": "Mixed currencies."})

    snapshot_lines = []
    for (ref, quantity), quote in zip(lines, quotes):
        medication = medications[ref]
        unit_price = Decimal(quote["unit_price"])
        snapshot_lines.append(
            {
                "medication_ref": ref,
                "brand_name": medication["brand_name"],
                "generic_name": medication["generic_name"],
                "strength": medication["strength"],
                "dosage_form": medication["dosage_form"],
                "pack_size": Decimal(medication["pack_size"]),
                "pack_unit": medication["pack_unit"],
                "quantity": quantity,
                "unit_price_snapshot": unit_price,
                "line_total": unit_price * quantity,
            }
        )

    try:
        with database.transaction() as session:
            order = orders.create(
                session,
                principal=principal,
                idempotency_key=idempotency_key,
                fingerprint=fingerprint,
                patient_name=patient_name,
                pharmacy=pharmacy,
                lines=snapshot_lines,
                note=note,
                currency=currencies.pop(),
            )
            session.refresh(order)
            return PlacementResult(order, replayed=False)
    except IntegrityError as exc:
        if not is_duplicate_key(exc, "uq_orders_patient_idempotency"):
            raise
    # طلب متزامن بنفس المفتاح التزم قبلنا: نرجع طلبه (FR-ORD-02، §5.1).
    with database.transaction() as session:
        existing = orders.find_by_key(session, principal.user_ref, idempotency_key)
        orders.ensure_same_request(existing, fingerprint)
        return PlacementResult(existing, replayed=True)
