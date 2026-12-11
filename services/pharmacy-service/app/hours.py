"""[قرار المستخدم] دوام الصيدلية: هل هي مفتوحة الآن، ومتى تُغلق أو تفتح.

الدوام وقت فتح ووقت إغلاق واحد لكل أيام الأسبوع (أو 24 ساعة)، مع أيام عطلة. إغلاق قبل
الفتح (18:00 → 02:00) دوام يعبر منتصف الليل، ويُحسب لليوم الذي بدأ فيه. الأيام بترقيم ISO:
الاثنين 1 … الأحد 7، كما في جداول الجرعات.

الدوام للعرض فقط: الطلب من صيدلية مغلقة مسموح، وتراه حين تفتح.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any

HOURS_FIELDS = ("open_24h", "opens_at", "closes_at", "closed_days")


def days_mask(days: list[int]) -> int:
    return sum(1 << (day - 1) for day in set(days))


def days_list(mask: int) -> list[int]:
    return [day for day in range(1, 8) if mask & (1 << (day - 1))]


def has_hours(pharmacy: Any) -> bool:
    return bool(pharmacy.open_24h) or pharmacy.opens_at is not None


def hours_view(pharmacy: Any) -> dict[str, Any] | None:
    """الدوام كما كتبه صاحب الصيدلية، أو None لصيدلية لم تكتبه بعد."""
    if not has_hours(pharmacy):
        return None
    return {
        "open_24h": bool(pharmacy.open_24h),
        "opens_at": pharmacy.opens_at.strftime("%H:%M") if pharmacy.opens_at else None,
        "closes_at": pharmacy.closes_at.strftime("%H:%M") if pharmacy.closes_at else None,
        "closed_days": days_list(pharmacy.closed_days or 0),
    }


def _intervals(pharmacy: Any, today: datetime) -> list[tuple[datetime, datetime]]:
    """فترات الفتح من أمس إلى ثمانية أيام قادمة، مدموجةً (24 ساعة متتالية = فترة واحدة)."""
    closed = set(days_list(pharmacy.closed_days or 0))
    spans: list[tuple[datetime, datetime]] = []
    for offset in range(-1, 9):
        day = today + timedelta(days=offset)
        if day.isoweekday() in closed:
            continue
        if pharmacy.open_24h:
            spans.append((day, day + timedelta(days=1)))
            continue
        start = day.replace(hour=pharmacy.opens_at.hour, minute=pharmacy.opens_at.minute)
        end = day.replace(hour=pharmacy.closes_at.hour, minute=pharmacy.closes_at.minute)
        if end <= start:
            end += timedelta(days=1)
        spans.append((start, end))
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def status(pharmacy: Any, now: datetime) -> dict[str, Any] | None:
    """{ is_open, changes_at: "HH:MM", changes_in_days, changes_weekday } بتوقيت الصيدلية.

    changes_at وقت الإغلاق إن كانت مفتوحة، ووقت الفتح القادم إن كانت مغلقة؛ و null لصيدلية
    مفتوحة دائمًا. changes_in_days: 0 اليوم، 1 غدًا، وهكذا. now بتوقيت الصيدلية (aware).
    """
    if not has_hours(pharmacy):
        return None
    local = now.replace(tzinfo=None, second=0, microsecond=0)
    today = local.replace(hour=0, minute=0)
    spans = _intervals(pharmacy, today)
    current = next(((start, end) for start, end in spans if start <= local < end), None)
    if current:
        change = current[1]
        # مفتوحة طوال الأيام المحسوبة: لا وقت إغلاق يُذكر.
        if change >= today + timedelta(days=8):
            return {"is_open": True, "changes_at": None, "changes_in_days": None, "changes_weekday": None}
    else:
        change = next((start for start, _ in spans if start > local), None)
        if change is None:  # لا يحدث: يوم واحد على الأقل مفتوح (chk_pharmacies_closed_days)
            return {"is_open": False, "changes_at": None, "changes_in_days": None, "changes_weekday": None}
    return {
        "is_open": current is not None,
        "changes_at": time(change.hour, change.minute).strftime("%H:%M"),
        "changes_in_days": (change.date() - today.date()).days,
        "changes_weekday": change.isoweekday(),
    }
