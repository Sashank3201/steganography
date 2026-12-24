"""Tell the workers that there is something to do.

The queue only carries job IDs. The database knows everything else and decides who may start a
job, so it does no harm if a message arrives twice, and a lost one is sent again (see upkeep.py).
"""

import logging
from collections.abc import Mapping
from uuid import UUID

from celery import Celery
from kombu.exceptions import OperationalError

from service.db.models import JobType
from service.settings import Settings

_log = logging.getLogger(__name__)

RUN_JOB = "steg.run_job"
UPKEEP = "steg.upkeep"
QUEUE = "steg-jobs"

SECONDS: Mapping[JobType, int] = dict.fromkeys(JobType, 120) | {JobType.MARK: 1200}
"""How long each kind of job may take. Marking makes a copy for every recipient."""


def connect(settings: Settings) -> Celery:
    app = Celery("steg", broker=settings.redis_url.get_secret_value())
    app.conf.update(
        accept_content=["json"],  # Never pickle: whoever could write to Redis could run code.
        task_serializer="json",
        task_ignore_result=True,
        task_default_queue=QUEUE,
        worker_prefetch_multiplier=1,  # Jobs take seconds, so nobody should hoard them.
        broker_connection_retry_on_startup=True,
        broker_transport_options={"socket_timeout": 10, "socket_connect_timeout": 5},
        # Once a minute. If no worker has time, the next reminder replaces this one.
        beat_schedule={"upkeep": {"task": UPKEEP, "schedule": 60.0, "options": {"expires": 55}}},
    )
    return app


def send(app: Celery, job_id: UUID, kind: JobType) -> None:
    """Ask for a job to be run. It is stopped politely after its time, and then by force."""
    seconds = SECONDS[kind]
    try:
        app.send_task(
            RUN_JOB,
            args=[str(job_id)],
            task_id=str(job_id),  # So that the worker's log mentions the job.
            soft_time_limit=seconds,
            time_limit=seconds + 15,
        )
    except OperationalError:  # The job is in the database, so upkeep will send it again.
        _log.warning("Job %s could not be sent to the queue yet", job_id)
