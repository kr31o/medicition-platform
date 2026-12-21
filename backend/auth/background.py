from medplat.config import database_settings
from medplat.db import Database
from medplat.events import OutboxPublisher
from medplat.worker import run_worker

from app.db import engine
from app.models import OutboxEvent


def run(stop) -> None:
    database = Database(database_settings("AUTH"), engine=engine)
    run_worker(
        "auth",
        stop=stop,
        runners=[OutboxPublisher(database=database, model=OutboxEvent, source="auth")],
    )
