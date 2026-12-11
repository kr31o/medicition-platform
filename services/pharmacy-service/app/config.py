"""إعدادات pharmacy-service من .env: الوثائق والدوام والمخزون (العملة ومهمة المطابقة).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from medplat.config import ConfigError, env_int, env_str, repo_path


@dataclass(frozen=True, slots=True)
class PharmacySettings:
    upload_dir: Path
    upload_max_bytes: int
    max_documents: int
    # المنطقة الزمنية لأوقات الدوام («مفتوحة الآن» أم «مغلقة»).
    timezone: ZoneInfo
    # المخزون: أسماء إعداداته INVENTORY_* بقيت كما كانت قبل الدمج.
    currency: str
    default_low_stock_threshold: int
    reconcile_min_age_minutes: int
    reconcile_max_age_minutes: int
    reconcile_interval_seconds: int


@lru_cache(maxsize=1)
def settings() -> PharmacySettings:
    min_age = env_int("INVENTORY_RECONCILE_MIN_AGE_MINUTES", 10, minimum=5, maximum=120)
    max_age = env_int("INVENTORY_RECONCILE_MAX_AGE_MINUTES", 24 * 60, minimum=min_age + 1, maximum=7 * 24 * 60)
    # عملة واحدة للمنصة: الليرة السورية (قرار صاحب المشروع). المواصفة لا تذكر العملة.
    currency = (env_str("INVENTORY_CURRENCY", "SYP") or "SYP").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        # تُخزن في orders.currency CHAR(3) ascii: قيمة مثل "د.أ" كانت ستُفشل كل طلب.
        raise ConfigError("INVENTORY_CURRENCY must be an ISO 4217 code of 3 letters, e.g. SYP.")
    tz = env_str("PHARMACY_TIMEZONE", "Asia/Amman")
    try:
        timezone = ZoneInfo(tz)
    except Exception as exc:  # ZoneInfoNotFoundError أو اسم غير صالح
        raise ConfigError(f"PHARMACY_TIMEZONE is not a valid IANA time zone: {tz}") from exc
    return PharmacySettings(
        upload_dir=repo_path(env_str("PHARMACY_UPLOAD_DIR", "var/uploads/pharmacy")),
        upload_max_bytes=env_int("PHARMACY_UPLOAD_MAX_BYTES", 5 * 1024 * 1024, minimum=1024, maximum=20 * 1024 * 1024),
        max_documents=env_int("PHARMACY_MAX_DOCUMENTS", 20, minimum=1, maximum=100),
        timezone=timezone,
        currency=currency,
        default_low_stock_threshold=env_int("INVENTORY_DEFAULT_LOW_STOCK_THRESHOLD", 5, minimum=0, maximum=100_000),
        reconcile_min_age_minutes=min_age,
        reconcile_max_age_minutes=max_age,
        reconcile_interval_seconds=env_int("INVENTORY_RECONCILE_INTERVAL_SECONDS", 300, minimum=10, maximum=3600),
    )
