from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from zoneinfo import ZoneInfo

from medplat.config import ConfigError, env_int, env_str


@dataclass(frozen=True, slots=True)
class HealthSettings:
    default_timezone: str
    missed_grace_minutes: int
    late_taken_window_hours: int
    early_window_minutes: int
    due_lookback_minutes: int
    missed_lookback_hours: int
    job_interval_seconds: int


@lru_cache(maxsize=1)
def settings() -> HealthSettings:
    tz = env_str("HEALTH_DEFAULT_TIMEZONE", "Asia/Amman")
    try:
        ZoneInfo(tz)
    except Exception as exc:  # ZoneInfoNotFoundError أو اسم غير صالح
        raise ConfigError(f"HEALTH_DEFAULT_TIMEZONE is not a valid IANA time zone: {tz}") from exc
    return HealthSettings(
        default_timezone=tz,
        missed_grace_minutes=env_int("HEALTH_MISSED_GRACE_MINUTES", 60, minimum=5, maximum=24 * 60),
        late_taken_window_hours=env_int("HEALTH_LATE_TAKEN_WINDOW_HOURS", 24, minimum=1, maximum=72),
        early_window_minutes=env_int("HEALTH_EARLY_WINDOW_MINUTES", 60, minimum=0, maximum=240),
        due_lookback_minutes=env_int("HEALTH_DUE_LOOKBACK_MINUTES", 10, minimum=1, maximum=60),
        missed_lookback_hours=env_int("HEALTH_MISSED_LOOKBACK_HOURS", 48, minimum=2, maximum=24 * 7),
        job_interval_seconds=env_int("HEALTH_JOB_INTERVAL_SECONDS", 60, minimum=5, maximum=3600),
    )
