from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from medplat.config import platform_settings
from medplat.web import configure_logging

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PeriodicJob:
    name: str
    interval_seconds: float
    func: Callable[[], None]
    initial_delay: float = 2.0


def _run_periodic(job: PeriodicJob, stop: threading.Event) -> None:
    stop.wait(job.initial_delay)
    while not stop.is_set():
        try:
            job.func()
        except Exception:
            logger.exception("Periodic job %s failed", job.name)
        stop.wait(job.interval_seconds)


def run_worker(
    service_name: str,
    *,
    stop,
    runners: Iterable[object] = (),
    jobs: Iterable[PeriodicJob] = (),
) -> None:
    configure_logging(f"{service_name}-worker", platform_settings().log_level)
    threads: list[threading.Thread] = []
    for runner in runners:
        name = type(runner).__name__
        threads.append(threading.Thread(target=runner.run, args=(stop,), name=name, daemon=True))
    for job in jobs:
        threads.append(
            threading.Thread(target=_run_periodic, args=(job, stop), name=job.name, daemon=True)
        )

    for thread in threads:
        thread.start()

    stop.wait()
    for thread in threads:
        thread.join(timeout=10)
