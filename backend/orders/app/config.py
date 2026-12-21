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
        max_items=env_int("ORDERS_MAX_ITEMS", 20, minimum=1, maximum=20),
        dispense_attempt_ttl_seconds=env_int("ORDERS_DISPENSE_ATTEMPT_TTL_SECONDS", 120, minimum=30, maximum=300),
        currency=(env_str("INVENTORY_CURRENCY", "SYP") or "SYP").strip().upper(),
        prescription_dir=repo_path(env_str("ORDERS_PRESCRIPTION_DIR", "uploads/prescriptions")),
        prescription_max_bytes=env_int(
            "ORDERS_PRESCRIPTION_MAX_BYTES", 5 * 1024 * 1024, minimum=1024, maximum=20 * 1024 * 1024
        ),
        max_open_prescriptions=env_int("ORDERS_MAX_OPEN_PRESCRIPTIONS", 10, minimum=1, maximum=100),
    )
