import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from sqlalchemy import inspect, update

import service.setup
from service import queue
from service.api.app import create_app
from service.backend import Backend
from service.db.connection import migrate
from service.db.models import Base, File, IdempotencyKey, Job, JobStatus
from service.settings import Settings
from service.worker.upkeep import look_after
from tests.jpegs import jpeg_bytes, landscape, scene
from tests.service.conftest import PASSWORD, upload

PHOTO = jpeg_bytes(scene(160, 120))


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> list[UUID]:
    """Collect what is sent to the queue."""
    jobs: list[UUID] = []
    monkeypatch.setattr("service.queue.send", lambda _, job_id, __: jobs.append(job_id))
    return jobs


def shift(backend: Backend, kind: type[Base], column: str, by: timedelta) -> None:
    with backend.sessions.begin() as session:
        session.execute(update(kind).values({column: getattr(kind, column) - by}))


def test_expired_files_are_deleted(alice: TestClient, backend: Backend) -> None:
    file_id = upload(alice, PHOTO)
    with backend.sessions.begin() as session:
        key = session.get_one(File, UUID(file_id)).storage_key

    look_after(backend)
    assert alice.get(f"/v1/files/{file_id}/content").content == PHOTO

    shift(backend, File, "expires_at", timedelta(hours=24))
    look_after(backend)
    assert alice.get(f"/v1/files/{file_id}").status_code == 404
    with pytest.raises(ClientError, match="NoSuchKey"):
        backend.storage.get(key)


def test_the_original_of_a_campaign_never_expires(alice: TestClient, backend: Backend) -> None:
    body = {
        "name": "Q3",
        "file_id": upload(alice, jpeg_bytes(landscape(200, 160))),
        "recipients": ["A"],
    }
    path = f"/v1/campaigns/{alice.post('/v1/campaigns', json=body).json()['id']}"
    copy = alice.get(
        f"/v1/files/{alice.get(path).json()['recipients'][0]['marked_file_id']}/content"
    ).content

    shift(backend, File, "expires_at", timedelta(days=365))
    look_after(backend)

    assert alice.get(path).json()["recipients"][0]["marked_file_id"] is None
    job = alice.post(f"{path}/trace", files={"file": copy}).json()
    assert alice.get(f"/v1/jobs/{job['id']}").json()["result"]["best_match"]["recipient"] == "A"


def test_jobs_whose_worker_died_are_given_up(
    alice: TestClient, backend: Backend, sent: list[UUID]
) -> None:
    job_id = alice.post("/v1/analyze", json={"file_id": upload(alice, PHOTO)}).json()["id"]
    with backend.sessions.begin() as session:
        session.execute(update(Job).values(status=JobStatus.RUNNING, started_at=datetime.now(UTC)))
    look_after(backend)
    assert alice.get(f"/v1/jobs/{job_id}").json()["status"] == "running"

    shift(backend, Job, "started_at", timedelta(minutes=5))
    look_after(backend)
    job = alice.get(f"/v1/jobs/{job_id}").json()
    assert (job["status"], job["error"]["code"]) == ("failed", "interrupted")


def test_lost_messages_are_sent_again(
    alice: TestClient, backend: Backend, sent: list[UUID]
) -> None:
    body = {"file_id": upload(alice, PHOTO)}
    job_id = UUID(alice.post("/v1/analyze", json=body).json()["id"])
    sent.clear()
    look_after(backend)
    assert sent == []  # It may just be about to arrive.

    shift(backend, Job, "created_at", timedelta(minutes=2))
    backend.redis.lpush(queue.QUEUE, "another job")
    look_after(backend)
    assert sent == []  # The queue is not empty, so this job is simply waiting for its turn.

    backend.redis.delete(queue.QUEUE)
    look_after(backend)
    assert sent == [job_id]


def test_old_jobs_and_requests_are_forgotten(alice: TestClient, backend: Backend) -> None:
    body = {"file_id": upload(alice, PHOTO)}
    alice.post("/v1/analyze", json=body, headers={"Idempotency-Key": "once"})

    def left() -> tuple[int, int]:
        with backend.sessions.begin() as session:
            return session.query(Job).count(), session.query(IdempotencyKey).count()

    look_after(backend)
    assert left() == (1, 1)
    shift(backend, IdempotencyKey, "created_at", timedelta(days=2))
    look_after(backend)
    assert left() == (1, 0)
    shift(backend, Job, "finished_at", timedelta(days=31))
    look_after(backend)
    assert left() == (0, 0)


def environment(settings: Settings) -> dict[str, str]:
    """Return the variables that make another process use the same settings."""
    secrets = {"master_key", "database_url", "redis_url", "storage_secret_key"}
    names = [*secrets, "storage_url", "storage_access_key", "storage_bucket"]
    values = {name: getattr(settings, name) for name in names}
    return {
        f"STEG_{name.upper()}": value.get_secret_value() if name in secrets else value
        for name, value in values.items()
    }


def test_a_real_worker_does_the_work(backend: Backend) -> None:
    """Everything else runs jobs directly. This test goes through Redis and a worker process."""
    client = TestClient(create_app(backend))
    account = {"email": "alice@example.com", "password": PASSWORD}
    client.post("/v1/auth/register", json=account)
    token = client.post("/v1/auth/login", json=account).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    body = {"file_id": upload(client, PHOTO), "password": PASSWORD, "message": "the eagle lands"}
    hidden = client.post("/v1/stego/embed", json=body).json()
    assert hidden["status"] == "queued"
    assert client.get(f"/v1/jobs/{hidden['id']}").json()["status"] == "queued"

    command = [sys.executable, "-m", "celery", "-A", "service.worker.app", "worker"]
    worker = subprocess.Popen(
        [*command, "--concurrency", "1", "--loglevel", "INFO", "--without-mingle"],
        env=os.environ | environment(backend.settings),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + 45
        while (job := client.get(f"/v1/jobs/{hidden['id']}").json())["status"] in (
            "queued",
            "running",
        ):
            assert time.monotonic() < deadline
            time.sleep(0.2)
    finally:
        worker.terminate()
        log, _ = worker.communicate(timeout=30)

    assert job["status"] == "done", log
    assert hidden["id"] in log
    assert PASSWORD not in log
    assert "eagle" not in log


def test_the_service_prepares_itself_from_its_environment(
    settings: Settings, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in environment(settings).items():
        monkeypatch.setenv(name, value)

    service.setup.main()  # Doing it again must be harmless.
    service.setup.main()

    with TestClient(create_app()) as client:
        assert client.get("/healthz").json() == {"database": "ok", "queue": "ok"}


def test_the_worker_process_runs_jobs_and_upkeep(
    alice: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch, sent: list[UUID]
) -> None:
    for name, value in environment(backend.settings).items():
        monkeypatch.setenv(name, value)
    from service.worker import app

    job_id = alice.post("/v1/analyze", json={"file_id": upload(alice, PHOTO)}).json()["id"]
    app.run_job(job_id)
    app.upkeep()

    assert alice.get(f"/v1/jobs/{job_id}").json()["status"] == "done"
    app._backend().close()


def test_the_migrations_create_exactly_the_tables_of_the_models(backend: Backend) -> None:
    with backend.engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_the_migrations_can_be_undone(backend: Backend) -> None:
    config = Config()
    config.set_main_option("script_location", "service.db:migrations")
    with backend.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "base")
        assert inspect(connection).get_table_names() == ["alembic_version"]
    migrate(backend.engine)
