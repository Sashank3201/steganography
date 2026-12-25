"""Things to look after every minute: expired files, stuck jobs and lost messages."""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from service import accounts, files, queue
from service.backend import Backend
from service.db.models import File, IdempotencyKey, Job, JobStatus, User
from service.errors import ServiceError
from service.worker.run import fail

_log = logging.getLogger(__name__)

_BATCH = 500
_GRACE = timedelta(minutes=1)
_REMEMBER_REQUESTS = timedelta(days=1)
_REMEMBER_JOBS = timedelta(days=30)


def look_after(backend: Backend) -> None:
    now = datetime.now(UTC)
    delete_expired_files(backend, now)
    delete_expired_guests(backend, now)
    give_up_on_stuck_jobs(backend, now)
    send_lost_jobs_again(backend, now)
    with backend.sessions.begin() as session:
        session.execute(
            delete(IdempotencyKey).where(IdempotencyKey.created_at < now - _REMEMBER_REQUESTS)
        )
        session.execute(delete(Job).where(Job.finished_at < now - _REMEMBER_JOBS))


def delete_expired_files(backend: Backend, now: datetime) -> None:
    with backend.sessions.begin() as session:
        expired = session.scalars(select(File).where(File.expires_at < now).limit(_BATCH)).all()
    files.remove(backend, expired)
    if expired:
        _log.info("Deleted %d expired files", len(expired))


def delete_expired_guests(backend: Backend, now: datetime) -> None:
    with backend.sessions.begin() as session:
        expired = session.scalars(select(User.id).where(User.expires_at < now).limit(_BATCH)).all()
    for user_id in expired:
        accounts.remove(backend, user_id)
    if expired:
        _log.info("Deleted %d guests", len(expired))


def give_up_on_stuck_jobs(backend: Backend, now: datetime) -> None:
    """Fail jobs whose worker was killed, for example because an image needed too much memory.

    They are not tried again. An image that kills one worker would kill the next one, too.
    """
    with backend.sessions.begin() as session:
        running = session.scalars(select(Job).where(Job.status == JobStatus.RUNNING)).all()
    for job in running:
        limit = timedelta(seconds=queue.SECONDS[job.type]) + _GRACE
        if job.started_at and job.started_at < now - limit:
            _log.warning("Gave up on job %s", job.id)
            message = "The job was interrupted. If this happens again, try a smaller image."
            fail(backend, job, ServiceError(500, "interrupted", message))


def send_lost_jobs_again(backend: Backend, now: datetime) -> None:
    """If jobs are waiting although the queue is empty, their messages were lost."""
    if backend.redis.llen(queue.QUEUE):
        return
    with backend.sessions.begin() as session:
        waiting = session.scalars(
            select(Job)
            .where(Job.status == JobStatus.QUEUED, Job.created_at < now - _GRACE)
            .order_by(Job.created_at)
            .limit(_BATCH)
        ).all()
    for job in waiting:
        queue.send(backend.queue, job.id, job.type)
