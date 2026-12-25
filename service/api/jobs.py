"""Start background jobs and tell how they are doing."""

import base64
from collections.abc import Mapping
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from service import logs, queue
from service.api.common import ERRORS, Account, AccountDep, BackendDep, owned, record
from service.api.once import Attempt, answer_once
from service.api.schemas import JobAnswer
from service.backend import Backend
from service.db.models import Job, JobStatus, JobType
from service.errors import ServiceError
from service.limits import check_rate

router = APIRouter(prefix="/v1", tags=["Jobs"], responses=ERRORS)

_JOBS_PER_MINUTE = 60

# Passwords wait here until a worker is free. If that takes longer, the job fails.
_WAITING_TIME = timedelta(hours=1)


def start(
    backend: Backend,
    account: Account,
    ip: str,
    attempt: Attempt | None,
    job: Job,
    secrets: Mapping[str, str] | None = None,
) -> JobAnswer:
    """Queue a job, unless the same request already did."""

    def create(session: Session) -> JobAnswer:
        add(backend, session, account, ip, job, secrets)
        return JobAnswer.model_validate(job)

    answer = answer_once(backend, account, attempt, JobAnswer, create)
    queue.send(backend.queue, answer.id, answer.type)
    return answer


def add(
    backend: Backend,
    session: Session,
    account: Account,
    ip: str,
    job: Job,
    secrets: Mapping[str, str] | None = None,
) -> None:
    """Enter a job into the database. Call queue.send() after the transaction."""
    check_rate(backend.redis, "jobs", str(account.id), _JOBS_PER_MINUTE, 60)
    active = session.scalar(
        select(func.count()).where(
            Job.owner_id == account.id, Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING])
        )
    )
    settings = backend.settings
    if (active or 0) >= (settings.max_guest_jobs if account.is_guest else settings.max_active_jobs):
        message = "You have too many unfinished jobs. Wait until some of them are done."
        raise ServiceError(429, "too_many_jobs", message, headers={"Retry-After": "10"})
    job.request_id = logs.request_id.get()
    session.add(job)
    session.flush()
    session.refresh(job)
    record(session, f"{job.type}.requested", ip, account.id, job)
    if secrets is not None:
        backend.vault.put(job.id, secrets, _WAITING_TIME)


@router.get("/jobs/{job_id}")
def get_job(job_id: UUID, account: AccountDep, backend: BackendDep) -> JobAnswer:
    """Ask how a job is doing. Extracted messages can only be picked up for a few minutes."""
    with backend.sessions.begin() as session:
        answer = JobAnswer.model_validate(owned(session, Job, job_id, account))
    if answer.type == JobType.EXTRACT and answer.status == JobStatus.DONE:
        answer.result = _message(backend, job_id)
    return answer


def _message(backend: Backend, job_id: UUID) -> dict[str, str | bool | None]:
    secrets = backend.vault.look(job_id)
    if secrets is None:
        return {"message": None, "message_base64": None, "expired": True}
    encoded = secrets["message_base64"]
    try:
        text = base64.b64decode(encoded).decode()
    except UnicodeDecodeError:
        text = None  # Not a text. Only the Base64 form can show it.
    return {"message": text, "message_base64": encoded, "expired": False}
