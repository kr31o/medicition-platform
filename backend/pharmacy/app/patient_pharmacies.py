from __future__ import annotations

from typing import Any

from flask import Blueprint, request

from app import medication_catalog, pharmacies, pharmacy_offers, pharmacy_search
from app.config import settings
from app.models import ACTIVE, Pharmacy, database
from medplat.internal import InternalClient
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, page_params
from medplat.web import DependencyUnavailable, NotFound, ok, page

public = Blueprint("pharmacy_public", __name__, url_prefix="/api/v1/pharmacies")

_NEARBY_PARAMS = ("lat", "lng", "medication_id", "quantity")
_NEARBY_LIMIT = 50


def _optional_location(fields: Fields):
    latitude = fields.number("lat", required=False, minimum=-90, maximum=90)
    longitude = fields.number("lng", required=False, minimum=-180, maximum=180)
    if (latitude is None) != (longitude is None) and not fields.errors:
        fields.errors["lat" if latitude is None else "lng"] = "lat and lng must be sent together."
    return latitude, 180.0 if longitude == -180 else longitude


def _nearby_query():
    fields = Fields(request.args, allowed=_NEARBY_PARAMS)
    latitude = fields.number("lat", minimum=-90, maximum=90)
    longitude = fields.number("lng", minimum=-180, maximum=180)
    if longitude == -180:
        longitude = 180.0
    medication_id = fields.uuid("medication_id")
    quantity = fields.integer("quantity", required=False, minimum=1, maximum=1000, default=1)
    fields.raise_if_invalid()
    return latitude, longitude, medication_id, quantity


def _nearby_offer(item, pharmacy, distance, quantity):
    return {
        **pharmacies.public_view(pharmacy),
        "distance_km": distance,
        "offer": {"unit_price": item.unit_price, "currency": settings().currency, "quantity": quantity},
    }


@public.get("")
@require_auth("PATIENT", "ADMIN")
def directory():
    fields = Fields(request.args, allowed=("lat", "lng", "q", "limit", "offset"))
    query = fields.string("q", required=False, max_len=100)
    latitude, longitude = _optional_location(fields)
    fields.raise_if_invalid()
    limit, offset = page_params(default_limit=20, max_limit=50)

    with database.transaction() as session:
        rows, total = pharmacy_search.directory(
            session, latitude=latitude, longitude=longitude, query=query, limit=limit, offset=offset
        )
        items = [{**pharmacies.public_view(pharmacy), "distance_km": distance} for pharmacy, distance in rows]
    return page(items, total=total, limit=limit, offset=offset)


@public.get("/nearby")
@require_auth("PATIENT", "ADMIN")
def nearby():
    latitude, longitude, medication_id, quantity = _nearby_query()

    with database.transaction() as session:
        found = pharmacy_search.nearest_offers(
            session,
            latitude=latitude,
            longitude=longitude,
            medication_ref=medication_id,
            quantity=quantity,
            limit=_NEARBY_LIMIT,
        )
        items = [_nearby_offer(item, pharmacy, distance, quantity) for item, pharmacy, distance in found]

    return ok(
        {
            "items": items,
            "search": {"medication_id": medication_id, "quantity": quantity},
        }
    )


_PHARMACIES_PER_ALTERNATIVE = 3


@public.get("/nearby/alternatives")
@require_auth("PATIENT", "ADMIN")
def nearby_alternatives():
    latitude, longitude, medication_id, quantity = _nearby_query()

    response = InternalClient("medication").post("/internal/v1/medications/alternatives", json={"medication_id": medication_id})
    if response.status == 404:
        raise NotFound("Medication not found.", code="MEDICATION_NOT_FOUND")
    if not response.ok:
        raise DependencyUnavailable("Alternatives could not be loaded right now.")
    entry = response.data["items"][0]
    alternatives = entry["alternatives"]
    search = {"medication_id": medication_id, "quantity": quantity}
    if not alternatives:
        return ok({"medication": entry["medication"], "items": [], "search": search})

    near: dict[str, list[dict[str, Any]]] = {a["id"]: [] for a in alternatives}
    with database.transaction() as session:
        rows = pharmacy_search.offers_anywhere(
            session,
            medication_refs=list(near),
            latitude=latitude,
            longitude=longitude,
            quantity=quantity,
        )
        for item, pharmacy, distance in rows:
            near[item.medication_ref].append(_nearby_offer(item, pharmacy, distance, quantity))

    items = [
        {"medication": a, "pharmacies": near[a["id"]][:_PHARMACIES_PER_ALTERNATIVE], "pharmacies_total": len(near[a["id"]])}
        for a in alternatives
    ]
    items.sort(key=lambda item: (0, item["pharmacies"][0]["distance_km"]) if item["pharmacies"] else (1, 0))
    return ok({"medication": entry["medication"], "items": items, "search": search})


_OFFERS_PER_MEDICATION = 3
_UNAVAILABLE_SHOWN = 5
_ALTERNATIVES_SHOWN = 3


def _offer_groups(rows: list[tuple[Any, Pharmacy, float | None]]) -> dict[str, dict[str, Any]]:
    currency = settings().currency
    groups: dict[str, dict[str, Any]] = {}
    for item, pharmacy, distance in rows:
        group = groups.setdefault(item.medication_ref, {"offers": [], "pharmacies_total": 0, "min_price": None})
        group["pharmacies_total"] += 1
        if group["min_price"] is None or item.unit_price < group["min_price"]:
            group["min_price"] = item.unit_price
        if len(group["offers"]) < _OFFERS_PER_MEDICATION:
            group["offers"].append(
                {**pharmacies.public_view(pharmacy), "distance_km": distance, "offer": {"unit_price": item.unit_price, "currency": currency}}
            )
    for group in groups.values():
        group["currency"] = currency
    return groups


@public.get("/search")
@require_auth("PATIENT", "ADMIN")
def unified_search():
    fields = Fields(request.args, allowed=("q", "category", "lat", "lng", "limit"))
    query = fields.string("q", required=False, max_len=100)
    category = fields.string("category", required=False, max_len=24)
    limit = fields.integer("limit", required=False, minimum=1, maximum=30, default=20)
    latitude, longitude = _optional_location(fields)
    if not fields.errors and not category and (not query or len(query) < 2):
        fields.errors["q"] = "Type at least two characters, or choose a category."
    fields.raise_if_invalid()

    ids = medication_catalog.search_ids(query, category, active_only=True)

    with database.transaction() as session:
        groups = _offer_groups(pharmacy_search.offers_anywhere(session, medication_refs=ids, latitude=latitude, longitude=longitude))
        found_pharmacies = (
            pharmacy_search.directory(session, latitude=latitude, longitude=longitude, query=query, limit=3, offset=0)[0] if query else []
        )
        pharmacy_views = [{**pharmacies.public_view(p), "distance_km": d} for p, d in found_pharmacies]

    available = [ref for ref in ids if ref in groups]
    unavailable = [ref for ref in ids if ref not in groups][:_UNAVAILABLE_SHOWN] if query else []

    alternatives: dict[str, list[dict[str, Any]]] = {}
    if unavailable:
        entries, alt_refs = medication_catalog.query_alternatives({"medication_ids": unavailable})
        with database.transaction() as session:
            alt_groups = _offer_groups(pharmacy_search.offers_anywhere(session, medication_refs=alt_refs, latitude=latitude, longitude=longitude))
        for entry in entries:
            alternatives[entry["medication"]["id"]] = [
                {"medication": a, **alt_groups[a["id"]]} for a in entry["alternatives"] if a["id"] in alt_groups
            ][:_ALTERNATIVES_SHOWN]

    records = medication_catalog.medication_info_all(available[:limit] + unavailable)
    medications = {ref: pharmacy_offers.public_medication(record) for ref, record in records.items()}
    return ok(
        {
            "query": query,
            "located": latitude is not None,
            "medications": [{"medication": medications[ref], **groups[ref]} for ref in available[:limit] if ref in medications],
            "medications_total": len(available),
            "unavailable": [
                {"medication": medications[ref], "alternatives": alternatives.get(ref, [])} for ref in unavailable if ref in medications
            ],
            "pharmacies": pharmacy_views,
        }
    )


@public.get("/<uuid:pharmacy_id>")
@require_auth()
def get_pharmacy(pharmacy_id):
    principal = current_principal()
    with database.transaction() as session:
        pharmacy = pharmacies.by_public_id(session, str(pharmacy_id))
    visible = pharmacy.status == ACTIVE or principal.is_admin or pharmacy.owner_user_ref == principal.user_ref
    if not visible:
        raise NotFound("Pharmacy not found.", code="PHARMACY_NOT_FOUND")
    return ok(pharmacies.public_view(pharmacy))


@public.get("/<uuid:pharmacy_id>/medications")
@require_auth("PATIENT")
def pharmacy_medications(pharmacy_id):
    fields = Fields(request.args, allowed=("q", "category", "limit", "offset"))
    query = fields.string("q", required=False, max_len=100)
    category = fields.string("category", required=False, max_len=24)
    fields.raise_if_invalid()
    limit, offset = page_params(default_limit=50, max_limit=100)

    with database.transaction() as session:
        pharmacy = pharmacies.by_public_id(session, str(pharmacy_id))
        if pharmacy.status != ACTIVE:
            raise NotFound("Pharmacy not found.", code="PHARMACY_NOT_FOUND")
        pharmacy_ref = pharmacy.public_id
        try:
            listed = pharmacy_offers.offers(
                session,
                pharmacy_ref=pharmacy_ref,
                query=query,
                category=category.upper() if category else None,
                limit=limit,
                offset=offset,
            )
        except DependencyUnavailable as exc:
            raise DependencyUnavailable("The pharmacy's medications could not be loaded right now.") from exc

    result = {**listed, "limit": limit, "offset": offset}
    if query:
        shown = {item["medication"]["id"] for item in listed["items"]}
        try:
            result["alternatives"] = pharmacy_offers.alternatives_here(pharmacy_ref, query, exclude=shown)
        except DependencyUnavailable:
            result["alternatives"] = []
    return ok(result)
