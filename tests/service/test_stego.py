import base64
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from fastapi.testclient import TestClient

from engine.stego import Mode, capacity
from service import queue
from service.backend import Backend
from service.db.models import Job, JobStatus
from service.worker.run import run
from tests.images import noise_png
from tests.jpegs import document, jpeg_bytes, recompress, scene
from tests.service.conftest import error_of, finished, upload
from tests.service.test_accounts import everything_in

PASSWORD = "a long enough password"
PHOTO = jpeg_bytes(scene())


def hide(client: TestClient, file_id: str, **options: Any) -> dict[str, Any]:
    body = {"file_id": file_id, "password": PASSWORD, "message": "Hi there"} | options
    return finished(client, client.post("/v1/stego/embed", json=body))


def reveal(client: TestClient, file_id: str, password: str = PASSWORD) -> dict[str, Any]:
    body = {"file_id": file_id, "password": password}
    return finished(client, client.post("/v1/stego/extract", json=body))


@pytest.mark.parametrize("mode", list(Mode))
def test_a_message_can_be_hidden_and_read_again(alice: TestClient, mode: Mode) -> None:
    hidden = hide(alice, upload(alice, PHOTO), message="Größe: 9 €", mode=mode.value)

    assert hidden["status"] == "done"
    assert hidden["error"] is None
    assert hidden["started_at"] <= hidden["finished_at"]
    read = reveal(alice, hidden["result"]["file_id"])
    assert read["result"]["message"] == "Größe: 9 €"
    assert not read["result"]["expired"]


def test_any_data_can_be_hidden(alice: TestClient) -> None:
    data = base64.b64encode(bytes(range(256))).decode()

    hidden = hide(alice, upload(alice, noise_png()), message=None, message_base64=data)
    result = reveal(alice, hidden["result"]["file_id"])["result"]

    assert result == {"message": None, "message_base64": data, "expired": False}


def test_a_robust_message_survives_recompression(alice: TestClient) -> None:
    hidden = hide(alice, upload(alice, PHOTO), mode="robust")
    stego = alice.get(f"/v1/files/{hidden['result']['file_id']}/content").content

    read = reveal(alice, upload(alice, recompress(stego, 75)))

    assert read["result"]["message"] == "Hi there"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"password": "too short"}, "weak_password"),
        ({"message": None}, "invalid_request"),
        ({"message_base64": "aGk="}, "invalid_request"),
        ({"message": None, "message_base64": "not base64!"}, "invalid_request"),
        ({"mode": "invisible"}, "invalid_request"),
        ({"file_id": "1"}, "invalid_request"),
    ],
)
def test_impossible_requests_are_refused_at_once(
    alice: TestClient, change: dict[str, Any], code: str
) -> None:
    body = {"file_id": upload(alice, PHOTO), "password": PASSWORD, "message": "Hi"} | change

    response = alice.post("/v1/stego/embed", json=body)

    assert (response.status_code, error_of(response)) == (422, code)


def test_a_failed_job_says_why(alice: TestClient) -> None:
    file_id = upload(alice, PHOTO)

    too_long = hide(alice, file_id, message="x" * 100_000)
    nothing = reveal(alice, file_id)

    assert (too_long["status"], too_long["error"]["code"]) == ("failed", "message_too_long")
    assert (nothing["status"], nothing["error"]["code"]) == ("failed", "no_message")
    assert too_long["result"] is None
    hidden = hide(alice, file_id)["result"]["file_id"]
    assert reveal(alice, hidden, "a wrong password")["error"]["code"] == "no_message"


def test_capacity_and_analysis(alice: TestClient) -> None:
    file_id = upload(alice, PHOTO)

    size = finished(alice, alice.post("/v1/stego/capacity", json={"file_id": file_id}))
    report = finished(alice, alice.post("/v1/analyze", json={"file_id": file_id}))

    assert size["result"] == {mode.value: value for mode, value in capacity(PHOTO).items()}
    assert 0 <= report["result"]["suspicion"] <= 1
    assert {"name", "suspicion", "finding"} == set(report["result"]["checks"][0])


def test_passwords_and_messages_are_never_stored(
    alice: TestClient, backend: Backend, caplog: pytest.LogCaptureFixture
) -> None:
    message = "the eagle lands at midnight"
    hidden = hide(alice, upload(alice, PHOTO), message=message)
    read = reveal(alice, hidden["result"]["file_id"])
    assert read["result"]["message"] == message

    names = [f"vault:{job['id']}" for job in (hidden, read)]
    in_redis = b"".join(v for v in backend.redis.mget(names) if isinstance(v, bytes))
    stored = everything_in(backend).encode() + in_redis + caplog.text.encode()

    assert in_redis  # The message waits there to be picked up, but encrypted.
    for secret in (message, PASSWORD):
        assert secret.encode() not in stored
        assert base64.b64encode(secret.encode()) not in stored


def test_an_extracted_message_is_forgotten_after_a_while(
    alice: TestClient, backend: Backend
) -> None:
    read = reveal(alice, hide(alice, upload(alice, PHOTO))["result"]["file_id"])
    name = f"vault:{read['id']}"
    assert 0 < backend.redis.ttl(name) <= 15 * 60

    backend.redis.delete(name)  # As if the time had passed.

    again = alice.get(f"/v1/jobs/{read['id']}").json()
    assert again["status"] == "done"
    assert again["result"] == {"message": None, "message_base64": None, "expired": True}


@pytest.fixture
def waiting(monkeypatch: pytest.MonkeyPatch) -> list[UUID]:
    """Collect jobs instead of running them."""
    jobs: list[UUID] = []
    monkeypatch.setattr("service.queue.send", lambda _, job_id, __: jobs.append(job_id))
    return jobs


def test_a_job_waits_for_a_worker(alice: TestClient, backend: Backend, waiting: list[UUID]) -> None:
    file_id = upload(alice, PHOTO)
    job = hide(alice, file_id)
    assert (job["status"], job["started_at"], job["result"]) == ("queued", None, None)

    run(backend, waiting[0])

    done = alice.get(f"/v1/jobs/{job['id']}").json()
    assert done["status"] == "done"


def test_a_job_runs_only_once(alice: TestClient, backend: Backend, waiting: list[UUID]) -> None:
    hide(alice, upload(alice, PHOTO))

    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda _: run(backend, waiting[0]), range(5)))
    run(backend, uuid4())  # Unknown jobs are ignored.

    assert alice.get(f"/v1/jobs/{waiting[0]}").json()["status"] == "done"
    assert everything_in(backend).count("image/jpeg") == 2  # The photo and one result.


def test_a_job_whose_file_or_password_is_gone_fails(
    alice: TestClient, backend: Backend, waiting: list[UUID]
) -> None:
    file_id = upload(alice, PHOTO)
    for _ in range(2):
        hide(alice, file_id)
    backend.redis.delete(f"vault:{waiting[0]}")
    run(backend, waiting[0])
    alice.delete(f"/v1/files/{file_id}")
    run(backend, waiting[1])

    codes = [alice.get(f"/v1/jobs/{job}").json()["error"]["code"] for job in waiting]
    assert codes == ["password_gone", "file_gone"]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ValueError("could not process 'the eagle lands at midnight'"), "internal_error"),
        (MemoryError(), "internal_error"),
        (SoftTimeLimitExceeded(), "timeout"),
    ],
)
def test_unexpected_failures_are_reported_without_details(
    alice: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: BaseException,
    code: str,
) -> None:
    def fail(*_: object) -> None:
        raise error

    monkeypatch.setattr("service.worker.stego.embed", fail)

    job = hide(alice, upload(alice, PHOTO))

    assert (job["status"], job["error"]["code"]) == ("failed", code)
    assert "eagle" not in str(job) + str([vars(record) for record in caplog.records])
    if code == "internal_error":
        (place,) = [vars(line)["error"] for line in caplog.records if "error" in vars(line)]
        assert type(error).__name__ in place
        assert "in embed_message" in place


def test_nobody_sees_or_uses_what_belongs_to_others(alice: TestClient, bob: TestClient) -> None:
    file_id = upload(alice, PHOTO)
    job_id = hide(alice, file_id)["id"]

    assert error_of(bob.get(f"/v1/jobs/{job_id}")) == "not_found"
    for path, more in (
        ("stego/capacity", {}),
        ("stego/embed", {"password": PASSWORD, "message": "Hi"}),
        ("stego/extract", {"password": PASSWORD}),
        ("analyze", {}),
    ):
        response = bob.post(f"/v1/{path}", json={"file_id": file_id} | more)
        assert (response.status_code, error_of(response)) == (404, "not_found")


def test_unfinished_jobs_are_limited(
    alice: TestClient, bob: TestClient, backend: Backend, waiting: list[UUID]
) -> None:
    body = {"file_id": upload(alice, PHOTO)}
    codes = [alice.post("/v1/analyze", json=body).status_code for _ in range(21)]
    assert codes == [202] * 20 + [429]
    assert error_of(alice.post("/v1/analyze", json=body)) == "too_many_jobs"

    assert bob.post("/v1/analyze", json={"file_id": upload(bob, PHOTO)}).status_code == 202
    run(backend, waiting[0])
    assert alice.post("/v1/analyze", json=body).status_code == 202


def test_a_repeated_request_does_not_start_a_second_job(
    alice: TestClient, bob: TestClient, backend: Backend, waiting: list[UUID]
) -> None:
    body = {"file_id": upload(alice, PHOTO), "password": PASSWORD, "message": "Hi"}
    headers = {"Idempotency-Key": "order 66"}

    first = alice.post("/v1/stego/embed", json=body, headers=headers)
    run(backend, waiting[0])
    second = alice.post("/v1/stego/embed", json=body, headers=headers)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert everything_in(backend).count("embed.requested") == 1

    other = alice.post("/v1/stego/embed", json=body | {"message": "Ho"}, headers=headers)
    assert (other.status_code, error_of(other)) == (422, "idempotency_key_reused")
    elsewhere = alice.post("/v1/analyze", json={"file_id": body["file_id"]}, headers=headers)
    assert error_of(elsewhere) == "idempotency_key_reused"
    mine = bob.post("/v1/analyze", json={"file_id": upload(bob, PHOTO)}, headers=headers)
    assert mine.status_code == 202


def test_a_failed_request_can_be_repeated_with_the_same_key(
    alice: TestClient, waiting: list[UUID]
) -> None:
    headers = {"Idempotency-Key": "order 67"}
    unknown = alice.post("/v1/analyze", json={"file_id": str(uuid4())}, headers=headers)
    assert unknown.status_code == 404

    body = {"file_id": upload(alice, PHOTO)}
    assert alice.post("/v1/analyze", json=body, headers=headers).status_code == 202


def test_two_identical_requests_at_the_same_moment_start_one_job(
    alice: TestClient, backend: Backend, waiting: list[UUID]
) -> None:
    body = {"file_id": upload(alice, PHOTO)}
    ready = Barrier(6)

    def send(_: int) -> str:
        ready.wait()
        response = alice.post("/v1/analyze", json=body, headers={"Idempotency-Key": "now"})
        assert response.status_code == 202, response.text
        return str(response.json()["id"])

    with ThreadPoolExecutor(6) as pool:
        ids = set(pool.map(send, range(6)))

    assert len(ids) == 1
    with backend.sessions.begin() as session:
        assert session.query(Job).count() == 1


def test_a_job_survives_a_queue_that_is_down(
    alice: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job is saved before it is sent, and upkeep sends it again later."""
    broken = queue.connect(
        backend.settings.model_copy(
            update={"redis_url": type(backend.settings.redis_url)("redis://127.0.0.1:1/0")}
        )
    )
    monkeypatch.undo()
    file_id = upload(alice, PHOTO)
    monkeypatch.setitem(backend.__dict__, "queue", broken)

    response = alice.post("/v1/analyze", json={"file_id": file_id})

    assert response.status_code == 202
    with backend.sessions.begin() as session:
        assert session.get_one(Job, UUID(response.json()["id"])).status == JobStatus.QUEUED


def test_documents_can_be_analyzed(alice: TestClient) -> None:
    file_id = upload(alice, jpeg_bytes(document()))

    report = finished(alice, alice.post("/v1/analyze", json={"file_id": file_id}))

    assert report["status"] == "done"
