from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from medplat.config import env_int, env_str, repo_path


@dataclass(frozen=True, slots=True)
class OrderSettings:
    max_items: int
    dispense_attempt_ttl_seconds: int
    currency: str
    prescription_dir: Path
    prescription_max_bytes: int
    max_open_prescriptions: int


@lru_cache(maxsize=1)
def settings() -> OrderSettings:
    return OrderSettings(
        # الحد الأعلى 20 لأن المخزون (pharmacy-service) يقبل 20 سطرًا كحد أقصى في التسعير والخصم:
        # طلب أكبر كان سيفشل دائمًا عند التسعير بـ 503.
        max_items=env_int("ORDER_MAX_ITEMS", 20, minimum=1, maximum=20),
        # يجب أن يبقى أقل بكثير من INVENTORY_RECONCILE_MIN_AGE_MINUTES (10 د).
        dispense_attempt_ttl_seconds=env_int("ORDER_DISPENSE_ATTEMPT_TTL_SECONDS", 120, minimum=30, maximum=300),
        # عملة المنصة (نفس إعداد المخزون في pharmacy-service): طلب الوصفة يُنشأ قبل أن يُسعَّر.
        currency=(env_str("INVENTORY_CURRENCY", "SYP") or "SYP").strip().upper(),
        # [قرار المستخدم] صور الوصفات على القرص المحلي، مثل وثائق الصيدليات.
        prescription_dir=repo_path(env_str("ORDER_PRESCRIPTION_DIR", "var/uploads/prescriptions")),
        prescription_max_bytes=env_int(
            "ORDER_PRESCRIPTION_MAX_BYTES", 5 * 1024 * 1024, minimum=1024, maximum=20 * 1024 * 1024
        ),
        # وصفات تنتظر الصيدليات أو موافقة المريض في وقت واحد: يمنع إغراق الصيدليات بالصور.
        max_open_prescriptions=env_int("ORDER_MAX_OPEN_PRESCRIPTIONS", 10, minimum=1, maximum=100),
    )
