"""Run one job from start to finish."""

import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import func, update

from engine.errors import StegError
from service import logs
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
    logs.job_id.set(str(job.id))
    logs.request_id.set(job.request_id)
    _log.info("Job started", extra={"type": job.type.value})
    try:
        result = _HANDLERS[job.type](backend, job)
    except StegError as error:
        fail(backend, job, from_engine(error))
    except ServiceError as error:
        fail(backend, job, error)
    except SoftTimeLimitExceeded:
        fail(backend, job, ServiceError(422, "timeout", "This took too long. Try a smaller image."))
    except Exception as error:
        _log.error("Unexpected error", extra={"error": logs.describe(error)})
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
    seconds = (datetime.now(UTC) - job.started_at).total_seconds() if job.started_at else None
    details = {
        "type": job.type.value,
        "seconds": seconds,
        "code": outcome.get("error", {}).get("code"),
    }
    _log.info("Job %s", status.value, extra=details)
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
