from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones

from app.config import settings
from medplat.util import utc_now


@lru_cache(maxsize=1)
def _known_zones() -> frozenset[str]:
    return frozenset(name for name in available_timezones() if "/" in name or name == "UTC")


def valid_timezone(name: str) -> bool:
    return name in _known_zones()


def local_today() -> date:
    return utc_to_local_date(utc_now(), settings().default_timezone)


def local_to_utc(day: date, at: time, tz: str) -> datetime:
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
    times = list(times)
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
