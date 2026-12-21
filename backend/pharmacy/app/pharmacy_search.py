from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import Session

from app.models import ACTIVE, PHARMACY_STATUSES, InventoryItem, Pharmacy


def _distance_metres(latitude: float, longitude: float):
    return func.ST_Distance_Sphere(
        func.Point(Pharmacy.longitude, Pharmacy.latitude),
        func.Point(literal(longitude), literal(latitude)),
    )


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
    rows = session.scalars(
        select(Pharmacy).where(*conditions).order_by(Pharmacy.created_at, Pharmacy.id).limit(limit).offset(offset)
    ).all()
    return list(rows), int(total)


def status_counts(session: Session) -> dict[str, int]:
    rows = session.execute(select(Pharmacy.status, func.count()).group_by(Pharmacy.status)).all()
    counts = {status: 0 for status in PHARMACY_STATUSES}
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

    distance_m = _distance_metres(latitude, longitude)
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
) -> list[tuple[InventoryItem, Pharmacy, float | None]]:
    if not medication_refs:
        return []
    conditions = [
        InventoryItem.medication_ref.in_(medication_refs),
        InventoryItem.is_available.is_(True),
        InventoryItem.quantity >= quantity,
        Pharmacy.status == ACTIVE,
    ]
    if latitude is None or longitude is None:
        joined = select(InventoryItem, Pharmacy).join(Pharmacy, Pharmacy.public_id == InventoryItem.pharmacy_ref)
        rows = session.execute(joined.where(*conditions).order_by(InventoryItem.unit_price, Pharmacy.name, InventoryItem.id)).all()
        return [(item, pharmacy, None) for item, pharmacy in rows]
    distance_m = _distance_metres(latitude, longitude)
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
) -> list[tuple[InventoryItem, Pharmacy, float]]:
    distance_m = _distance_metres(latitude, longitude)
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
