"""The worker process. Start it with: celery -A service.worker.app worker

One more process, "celery -A service.worker.app beat", asks for the upkeep every minute.
"""

from functools import cache
from uuid import UUID

import cv2
from celery.signals import setup_logging

from service import logs, queue
from service.backend import Backend
from service.settings import Settings
from service.worker.run import run
from service.worker.upkeep import look_after

# There is one process for every core already, so none of them may use several. This has to happen
# before Celery copies this process: a copy has no threads, and OpenCV would wait for them forever.
cv2.setNumThreads(1)

app = queue.connect(Settings())


@setup_logging.connect
def _log_as_json(**_: object) -> None:
    """Celery leaves the log alone if somebody else takes care of it."""
    logs.configure()


@cache
def _backend() -> Backend:
    """Connect once per process. Connections must not be shared between processes."""
    return Backend.connect(Settings())


@app.task(name=queue.RUN_JOB)
def run_job(job_id: str) -> None:
    run(_backend(), UUID(job_id))


@app.task(name=queue.UPKEEP)
def upkeep() -> None:
    look_after(_backend())
