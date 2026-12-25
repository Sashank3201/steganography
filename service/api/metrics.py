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

_RECENTLY = "finished_at > now() - interval '5 minutes'"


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
        rows = connection.execute(
            text("SELECT type, status, count(*) FROM jobs WHERE finished_at IS NULL GROUP BY 1, 2")
        )
        counts = {(kind, status): count for kind, status, count in rows}
        for kind in JobType:
            for status in (JobStatus.QUEUED, JobStatus.RUNNING):
                unfinished.add_metric([kind, status], counts.get((kind.value, status.value), 0))
        yield unfinished

        oldest = GaugeMetricFamily(
            "steg_oldest_waiting_job_seconds", "For how long the first job in the queue has waited"
        )
        age = "extract(epoch FROM now() - min(created_at))"
        waiting = f"SELECT {age} FROM jobs WHERE status = 'queued'"  # noqa: S608 - no input
        oldest.add_metric([], float(connection.scalar(text(waiting)) or 0))
        yield oldest

        finished = GaugeMetricFamily(
            "steg_jobs_finished", "Jobs finished within five minutes", labels=["type", "status"]
        )
        query = f"SELECT type, status, count(*) FROM jobs WHERE {_RECENTLY} GROUP BY 1, 2"  # noqa: S608
        for kind, status, count in connection.execute(text(query)):
            finished.add_metric([kind, status], count)
        yield finished

        errors = GaugeMetricFamily(
            "steg_jobs_errors", "Why jobs failed within five minutes", labels=["code"]
        )
        query = f"SELECT error->>'code', count(*) FROM jobs WHERE {_RECENTLY} AND status = 'failed' GROUP BY 1"  # noqa: E501, S608
        for code, count in connection.execute(text(query)):
            errors.add_metric([code], count)
        yield errors

        seconds = GaugeMetricFamily(
            "steg_job_seconds",
            "How long jobs took that finished within five minutes",
            labels=["type", "quantile"],
        )
        for quantile in ("0.5", "0.95"):
            query = (
                f"SELECT type, percentile_cont({quantile}) WITHIN GROUP "  # noqa: S608
                "(ORDER BY extract(epoch FROM finished_at - started_at)) "
                f"FROM jobs WHERE {_RECENTLY} AND status = 'done' GROUP BY 1"
            )
            for kind, value in connection.execute(text(query)):
                seconds.add_metric([kind, quantile], float(value))
        yield seconds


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
