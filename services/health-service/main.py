"""health-service: الـ API أو العامل في الخلفية.

    python main.py api       الـ API على منفذ الخدمة (HEALTH_SERVICE_PORT في .env)
    python main.py worker    العامل في الخلفية (تفاصيله أدناه)

العامل:
    - يوصّل أحداث الـ outbox (تذكيرات الجرعات، دواء على وشك النفاد...) إلى notification.
    - كل دقيقة: تذكيرات الجرعات، وتعليم الفائتة.

والـ API نفسها تستقبل order.OrderDispensed (يبني سجل أدوية المريض) و order.OrderItemDosePlanned
(طريقة استعمال كتبها الصيدلي بعد الصرف، فيضيف جدولًا مقترحًا) على POST /internal/v1/events.

scripts/dev.py يشغّل الاثنين لكل خدمة، فلا حاجة لتشغيلهما باليد.
"""

from __future__ import annotations

import sys

from medplat.config import env_str, service_port
from medplat.events import OutboxPublisher
from medplat.worker import PeriodicJob, run_worker

from app.config import settings
from app.jobs import run_all
from app.models import OutboxEvent, database


def api() -> None:
    from app import create_app

    create_app().run(
        host=env_str("HEALTH_SERVICE_HOST", "127.0.0.1"),
        port=service_port("health"),
        threaded=True,
        use_reloader=False,
    )


def worker() -> None:
    run_worker(
        "health",
        runners=[OutboxPublisher(database=database, model=OutboxEvent, source="health")],
        jobs=[PeriodicJob("dose-jobs", settings().job_interval_seconds, run_all, initial_delay=5)],
    )


if __name__ == "__main__":
    {"api": api, "worker": worker}[sys.argv[1] if len(sys.argv) > 1 else "api"]()
