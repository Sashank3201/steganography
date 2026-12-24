"""Run one job from start to finish."""

import logging
import traceback
from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import func, update

from engine.errors import StegError
from service.backend import Backend
from service.db.models import Campaign, CampaignStatus, Job, JobStatus, JobType
from service.errors import ServiceError, from_engine
from service.worker import campaigns, stego

_log = logging.getLogger(__name__)

_HANDLERS: Mapping[JobType, Callable[[Backend, Job], dict[str, Any]]] = {
    JobType.CAPACITY: stego.measure_capacity,
    JobType.EMBED: stego.embed_message,
    JobType.EXTRACT: stego.extract_message,
    JobType.ANALYZE: stego.analyze_image,
    JobType.MARK: campaigns.mark_copies,
    JobType.TRACE: campaigns.trace_leak,
}


def run(backend: Backend, job_id: UUID) -> None:
    """Run a job, unless somebody already has. Failures are saved with the job, never raised."""
    job = _claim(backend, job_id)
    if job is None:
        return
    try:
        result = _HANDLERS[job.type](backend, job)
    except StegError as error:
        fail(backend, job, from_engine(error))
    except ServiceError as error:
        fail(backend, job, error)
    except SoftTimeLimitExceeded:
        fail(backend, job, ServiceError(422, "timeout", "This took too long. Try a smaller image."))
    except Exception as error:
        # Show where it happened, but not the error's text. It might quote a message or password.
        place = "".join(traceback.format_tb(error.__traceback__))
        _log.error("Job %s failed with %s\n%s", job.id, type(error).__name__, place)
        message = "Something went wrong on our side."
        fail(backend, job, ServiceError(500, "internal_error", message))
    else:
        _finish(backend, job, JobStatus.DONE, result=result)


def fail(backend: Backend, job: Job, error: ServiceError) -> None:
    details = {"code": error.code, "message": error.message}
    _finish(backend, job, JobStatus.FAILED, error=details)


def _claim(backend: Backend, job_id: UUID) -> Job | None:
    """Start a job, or return None if it was started before.

    The database changes the status in one step. So even if two workers get the same message, only
    one of them finds the job still waiting.
    """
    with backend.sessions.begin() as session:
        return session.scalar(
            update(Job)
            .where(Job.id == job_id, Job.status == JobStatus.QUEUED)
            .values(status=JobStatus.RUNNING, started_at=func.now())
            .returning(Job)
        )


def _finish(backend: Backend, job: Job, status: JobStatus, **outcome: dict[str, Any]) -> None:
    with backend.sessions.begin() as session:
        session.execute(
            update(Job)
            .where(Job.id == job.id, Job.status == JobStatus.RUNNING)
            .values(status=status, finished_at=func.now(), **outcome)
        )
        if job.type == JobType.MARK:
            ready = CampaignStatus.READY if status == JobStatus.DONE else CampaignStatus.FAILED
            session.execute(
                update(Campaign).where(Campaign.id == job.campaign_id).values(status=ready)
            )
