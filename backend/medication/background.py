from medplat.events import OutboxPublisher
from medplat.worker import PeriodicJob, run_worker

from app.models import OutboxEvent, database
from app.stock import settle_supplies


def run(stop) -> None:
    run_worker(
        "medication",
        stop=stop,
        runners=[OutboxPublisher(database=database, model=OutboxEvent, source="medication")],
        jobs=[PeriodicJob(name="stock-supply-settlement", interval_seconds=60, func=settle_supplies, initial_delay=20)],
    )
