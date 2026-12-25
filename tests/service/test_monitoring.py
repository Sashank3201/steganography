import io
import json
import logging
import re
import sys
from collections.abc import Callable, Iterator
from datetime import timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text, update

from service import logs
from service.api.app import create_app
from service.backend import Backend
from service.db.models import Job
from service.worker.run import run
from tests.jpegs import jpeg_bytes, scene
from tests.service.conftest import finished, upload

PHOTO = jpeg_bytes(scene(160, 120))
SECRET = "the eagle lands at midnight"


def metrics(client: TestClient) -> dict[str, float]:
    response = client.get("/metrics")
    assert response.status_code == 200
    lines = [line for line in response.text.splitlines() if not line.startswith("#")]
    return {name: float(value) for name, value in (line.rsplit(" ", 1) for line in lines)}


def test_requests_are_counted_and_timed_by_endpoint(alice: TestClient) -> None:
    before = metrics(alice)
    file_id = upload(alice, PHOTO)
    for _ in range(3):
        alice.get(f"/v1/files/{file_id}")
    alice.get("/v1/files/1")
    after = metrics(alice)

    def more(method: str, path: str, status: int) -> float:
        name = f'steg_request_seconds_count{{method="{method}",path="{path}",status="{status}"}}'
        return after.get(name, 0) - before.get(name, 0)

    assert more("GET", "/v1/files/{file_id}", 200) == 3
    assert more("GET", "/v1/files/{file_id}", 422) == 1
    assert more("POST", "/v1/files", 201) == 1


def test_strangers_cannot_flood_the_metrics_with_new_names(client: TestClient) -> None:
    for number in range(20):
        client.get(f"/wp-admin/{number}")
        client.request(f"HACK{number}", "/healthz")

    paths = {name for name in metrics(client) if "wp-admin" in name or "HACK" in name}
    assert paths == set()
    assert any('path="other"' in name for name in metrics(client))


def test_jobs_are_counted_by_what_became_of_them(
    alice: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_id = upload(alice, PHOTO)
    finished(alice, alice.post("/v1/analyze", json={"file_id": file_id}))
    body = {"file_id": file_id, "password": "a long enough password"}
    finished(alice, alice.post("/v1/stego/extract", json=body))
    monkeypatch.setattr("service.queue.send", lambda *_: None)
    alice.post("/v1/stego/capacity", json={"file_id": file_id})
    with backend.sessions.begin() as session:
        session.execute(
            update(Job)
            .where(Job.type == "capacity")
            .values(created_at=Job.created_at - timedelta(minutes=3))
        )

    now = metrics(alice)

    assert now['steg_jobs_finished{status="done",type="analyze"}'] == 1
    assert now['steg_jobs_finished{status="failed",type="extract"}'] == 1
    assert now['steg_jobs_errors{code="no_message"}'] == 1
    assert now['steg_jobs{status="queued",type="capacity"}'] == 1
    assert 180 <= now["steg_oldest_waiting_job_seconds"] < 200
    assert 0 < now['steg_job_seconds{quantile="0.95",type="analyze"}'] < 30


def test_without_any_jobs_the_metrics_still_work(client: TestClient) -> None:
    now = metrics(client)

    assert now["steg_oldest_waiting_job_seconds"] == 0
    assert now['steg_jobs{status="queued",type="mark"}'] == 0


def test_the_age_of_the_last_backup_is_known(client: TestClient, backend: Backend) -> None:
    assert "steg_last_backup_seconds" not in metrics(client)

    with backend.engine.begin() as connection:
        for hours in (50, 2):
            connection.execute(
                text(
                    "INSERT INTO audit_logs (action, created_at) "
                    "VALUES ('backup.finished', now() - make_interval(hours => :hours))"
                ),
                {"hours": hours},
            )

    assert 7200 <= metrics(client)["steg_last_backup_seconds"] < 7300


@pytest.fixture
def log(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], list[dict[str, object]]]]:
    """Log as in production, and return a function that reads what was logged."""
    output = io.StringIO()
    before = logging.root.handlers, logging.root.level
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", output)
        logs.configure()
    yield lambda: [json.loads(line) for line in output.getvalue().splitlines()]
    logging.root.handlers, logging.root.level = before


def test_one_request_id_follows_a_job_into_the_worker(
    alice: TestClient, backend: Backend, log: Callable[[], list[dict[str, object]]]
) -> None:
    waiting: list[UUID] = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("service.queue.send", lambda _, job_id, __: waiting.append(job_id))
        file_id = upload(alice, PHOTO)
        response = alice.post("/v1/analyze", json={"file_id": file_id})
    request_id = response.headers["X-Request-ID"]
    run(backend, waiting[0])

    about_it = [line for line in log() if line.get("request_id") == request_id]
    messages = [line["message"] for line in about_it]
    assert messages == ["POST /v1/analyze", "Job started", "Job done"]
    assert about_it[0]["status"] == 202
    assert about_it[1]["job_id"] == about_it[2]["job_id"] == str(waiting[0])
    assert about_it[2]["type"] == "analyze"
    assert isinstance(about_it[2]["seconds"], float)


def test_every_answer_has_a_request_id_of_its_own(client: TestClient) -> None:
    ids = {client.get("/healthz").headers["X-Request-ID"] for _ in range(5)}
    chosen = client.get("/healthz", headers={"X-Request-ID": "mine\r\nInjected: yes"})

    assert len(ids) == 5
    assert all(re.fullmatch(r"[0-9a-f]{32}", request_id) for request_id in ids)
    assert "mine" not in chosen.headers["X-Request-ID"]


def test_errors_are_logged_without_what_they_say(
    log: Callable[[], list[dict[str, object]]],
) -> None:
    """The text of an error often quotes the value that caused it."""
    try:
        int(SECRET)
    except ValueError:
        logging.getLogger("service").exception("It failed")

    (line,) = log()
    assert line["message"] == "It failed"
    assert line["level"] == "error"
    assert "ValueError" in str(line["error"])
    assert "test_errors_are_logged_without_what_they_say" in str(line["error"])
    assert SECRET not in str(line)


def test_a_bug_can_be_found_by_its_request_id(
    backend: Backend,
    monkeypatch: pytest.MonkeyPatch,
    log: Callable[[], list[dict[str, object]]],
) -> None:
    def fail(*_: object) -> None:
        raise ValueError(SECRET)

    monkeypatch.setattr("service.api.accounts.check_rate", fail)
    client = TestClient(create_app(backend), raise_server_exceptions=False)
    response = client.post("/v1/auth/login", json={"email": "a@example.com", "password": "x"})
    request_id = response.headers["X-Request-ID"]

    assert response.status_code == 500
    assert request_id in response.json()["error"]["message"]
    (bug,) = [line for line in log() if line["level"] == "error"]
    assert bug["request_id"] == request_id
    assert "in login" in str(bug["error"])
    assert SECRET not in str(log())
