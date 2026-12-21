from medplat.events import OutboxPublisher
from medplat.worker import PeriodicJob, run_worker

from app.config import settings
from app.models import OutboxEvent, database
from app.stock_reconciliation import reconcile_once


def run(stop) -> None:
    run_worker(
        "pharmacy",
        stop=stop,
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
