"""Numbers for Prometheus: how the API is doing, and what becomes of the jobs.

The workers do not report anything themselves. A worker that was killed could not do it anymore,
and that is exactly when the numbers matter. The database knows when each job was queued, started
and finished, so everything about jobs comes from there.
"""

import os
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

# The API runs in several processes. They share their numbers through files in this folder, which
# has to exist before prometheus_client is loaded.
if shared := os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
    Path(shared).mkdir(exist_ok=True)

from prometheus_client import CollectorRegistry, Histogram, generate_latest, multiprocess
from prometheus_client import registry as registries
from prometheus_client.core import GaugeMetricFamily

from service.db.models import JobStatus, JobType

REQUESTS = Histogram(
    "steg_request_seconds",
    "How long requests took",
    ["method", "path", "status"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

_UNFINISHED = text("""
    SELECT type, status, count(*) FROM jobs WHERE finished_at IS NULL GROUP BY type, status
""")
_OLDEST = text("""
    SELECT extract(epoch FROM now() - min(created_at)) FROM jobs WHERE status = 'queued'
""")
_FINISHED = text("""
    SELECT type, status, count(*) FROM jobs
    WHERE finished_at > now() - interval '5 minutes' GROUP BY type, status
""")
_ERRORS = text("""
    SELECT error->>'code', count(*) FROM jobs
    WHERE finished_at > now() - interval '5 minutes' AND status = 'failed' GROUP BY 1
""")
_SECONDS = text("""
    SELECT type, percentile_cont(ARRAY[0.5, 0.95])
        WITHIN GROUP (ORDER BY extract(epoch FROM finished_at - started_at))
    FROM jobs WHERE finished_at > now() - interval '5 minutes' AND status = 'done' GROUP BY type
""")
_LAST_BACKUP = text("""
    SELECT extract(epoch FROM now() - max(created_at)) FROM audit_logs
    WHERE actor_id IS NULL AND action = 'backup.finished'
""")


class JobCollector(registries.Collector):
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def collect(self) -> Iterator[GaugeMetricFamily]:
        try:
            with self._engine.connect() as connection:
                families = list(self._families(connection))
        except SQLAlchemyError:
            families = []
        reachable = GaugeMetricFamily("steg_database_reachable", "Whether the database answers")
        reachable.add_metric([], 1 if families else 0)
        yield from [reachable, *families]

    def _families(self, connection: Connection) -> Iterator[GaugeMetricFamily]:
        unfinished = GaugeMetricFamily(
            "steg_jobs", "Jobs that are waiting or running right now", labels=["type", "status"]
        )
        counts = {(kind, status): n for kind, status, n in connection.execute(_UNFINISHED)}
        for kind in JobType:
            for status in (JobStatus.QUEUED, JobStatus.RUNNING):
                unfinished.add_metric([kind, status], counts.get((kind.value, status.value), 0))
        yield unfinished

        oldest = GaugeMetricFamily(
            "steg_oldest_waiting_job_seconds", "For how long the first job in the queue has waited"
        )
        oldest.add_metric([], float(connection.scalar(_OLDEST) or 0))
        yield oldest

        finished = GaugeMetricFamily(
            "steg_jobs_finished", "Jobs finished within five minutes", labels=["type", "status"]
        )
        for kind, status, count in connection.execute(_FINISHED):
            finished.add_metric([kind, status], count)
        yield finished

        errors = GaugeMetricFamily(
            "steg_jobs_errors", "Why jobs failed within five minutes", labels=["code"]
        )
        for code, count in connection.execute(_ERRORS):
            errors.add_metric([code], count)
        yield errors

        seconds = GaugeMetricFamily(
            "steg_job_seconds",
            "How long jobs took that finished within five minutes",
            labels=["type", "quantile"],
        )
        for kind, (half, most) in connection.execute(_SECONDS):
            seconds.add_metric([kind, "0.5"], float(half))
            seconds.add_metric([kind, "0.95"], float(most))
        yield seconds

        if (age := connection.scalar(_LAST_BACKUP)) is not None:
            backup = GaugeMetricFamily(
                "steg_last_backup_seconds", "How long ago the last backup was finished"
            )
            backup.add_metric([], float(age))
            yield backup


def export(engine: Engine) -> bytes:
    """Return all current numbers in the format that Prometheus reads."""
    jobs = CollectorRegistry()
    jobs.register(JobCollector(engine))
    if shared:
        requests = CollectorRegistry()
        multiprocess.MultiProcessCollector(requests)  # type: ignore[no-untyped-call]
    else:
        requests = registries.REGISTRY
    return generate_latest(requests) + generate_latest(jobs)
