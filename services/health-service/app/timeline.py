"""حساب مواعيد الجرعات — دوال صافية بلا قاعدة بيانات، تُختبر وحدها.

الجدول يُعرَّف بالتوقيت المحلي للمريض ("8 صباحًا كل اثنين وخميس في
عمّان")، لكن كل ما يُخزَّن ويُقارَن هو UTC (BR-024). التحويل يحدث هنا
فقط، بمكتبة zoneinfo القياسية وقاعدة tzdata، فيبقى صحيحًا حتى في مناطق
فيها توقيت صيفي.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones


@lru_cache(maxsize=1)
def _known_zones() -> frozenset[str]:
    # أسماء IANA الحقيقية فقط. ZoneInfo("America") كان يرمي IsADirectoryError
    # (500)، و "localtime" و "Factory" كانت تُقبل وهي ليست مناطق مريض.
    return frozenset(name for name in available_timezones() if "/" in name or name == "UTC")


def valid_timezone(name: str) -> bool:
    return name in _known_zones()


def local_to_utc(day: date, at: time, tz: str) -> datetime:
    """وقت محلي → UTC بلا tzinfo. ساعة غير موجودة (قفزة صيفية) تُزاح تلقائيًا."""
    local = datetime.combine(day, at).replace(tzinfo=ZoneInfo(tz))
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def utc_to_local_date(moment: datetime, tz: str) -> date:
    return moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz)).date()


@dataclass(frozen=True, slots=True)
class ScheduleShape:
    start_date: date
    end_date: date | None
    timezone: str
    days: frozenset[int]


@dataclass(frozen=True, slots=True)
class Occurrence:
    dose_time_id: int
    scheduled_date: date
    scheduled_at: datetime


def is_scheduled_day(shape: ScheduleShape, day: date) -> bool:
    if day < shape.start_date or (shape.end_date is not None and day > shape.end_date):
        return False
    return day.isoweekday() in shape.days


def occurrences(
    shape: ScheduleShape,
    times: Iterable[tuple[int, time]],
    window_start: datetime,
    window_end: datetime,
) -> Iterator[Occurrence]:
    """كل جرعة موعدها (UTC) ضمن [window_start, window_end)."""
    times = list(times)
    # الأيام المحلية التي قد تقع جرعاتها في النافذة، مع يوم هامش من كل جهة
    # لأن الفرق بين المحلي و UTC قد يعبر منتصف الليل.
    first = utc_to_local_date(window_start, shape.timezone) - timedelta(days=1)
    last = utc_to_local_date(window_end, shape.timezone) + timedelta(days=1)
    day = first
    while day <= last:
        if is_scheduled_day(shape, day):
            for dose_time_id, at in times:
                moment = local_to_utc(day, at, shape.timezone)
                if window_start <= moment < window_end:
                    yield Occurrence(dose_time_id, day, moment)
        day += timedelta(days=1)
