"""pharmacy-service: الـ API أو العامل في الخلفية.

    python main.py api       الـ API على منفذ الخدمة (PHARMACY_SERVICE_PORT في .env)
    python main.py worker    العامل: يوصّل أحداث outbox_events إلى الخدمات المشتركة بها، ويطابق خصومات الصرف دوريًا.

scripts/dev.py يشغّل الاثنين لكل خدمة، فلا حاجة لتشغيلهما باليد.
"""

from __future__ import annotations

import sys

from medplat.config import env_str, service_port
from medplat.events import OutboxPublisher
from medplat.worker import PeriodicJob, run_worker

from app.config import settings
from app.models import OutboxEvent, database
from app.reconcile import reconcile_once


def api() -> None:
    from app import create_app

    create_app().run(
        host=env_str("PHARMACY_SERVICE_HOST", "127.0.0.1"),
        port=service_port("pharmacy"),
        threaded=True,
        use_reloader=False,
    )


def worker() -> None:
    run_worker(
        "pharmacy",
        runners=[OutboxPublisher(database=database, model=OutboxEvent, source="pharmacy")],
        jobs=[
            PeriodicJob(
                name="deduction-reconciliation",
                interval_seconds=settings().reconcile_interval_seconds,
                func=reconcile_once,
                initial_delay=30,
            )
        ],
    )


if __name__ == "__main__":
    {"api": api, "worker": worker}[sys.argv[1] if len(sys.argv) > 1 else "api"]()
