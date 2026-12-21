from medplat.events import OutboxPublisher
from medplat.worker import PeriodicJob, run_worker

from app.config import settings
from app.dose_reminders import run_all
from app.models import OutboxEvent, database


def run(stop) -> None:
    run_worker(
        "health",
        stop=stop,
        runners=[OutboxPublisher(database=database, model=OutboxEvent, source="health")],
        jobs=[PeriodicJob("dose-jobs", settings().job_interval_seconds, run_all, initial_delay=5)],
    )
