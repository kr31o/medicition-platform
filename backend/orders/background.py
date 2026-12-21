from medplat.events import OutboxPublisher
from medplat.worker import run_worker

from app.models import OutboxEvent, database


def run(stop) -> None:
    run_worker(
        "orders",
        stop=stop,
        runners=[OutboxPublisher(database=database, model=OutboxEvent, source="orders")],
    )
