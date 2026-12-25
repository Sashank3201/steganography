import re
import time
from datetime import UTC, datetime, timedelta

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from sqlalchemy import update

from service.api.app import create_app
from service.backend import Backend
from service.db.models import AuditLog, Base, Campaign, File, IdempotencyKey, Job, User
from service.worker.upkeep import look_after
from tests.jpegs import jpeg_bytes, landscape
from tests.service.conftest import PASSWORD, error_of, finished, upload

PICTURE = jpeg_bytes(landscape(200, 160))


@pytest.fixture
def guest(client: TestClient) -> TestClient:
    answer = client.post("/v1/auth/guest")
    assert answer.status_code == 201, answer.text
    token = answer.json()["access_token"]
    return TestClient(client.app, headers={"Authorization": f"Bearer {token}"})


def count(backend: Backend, *kinds: type[Base]) -> list[int]:
    with backend.sessions.begin() as session:
        return [session.query(kind).count() for kind in kinds]


def is_stored(backend: Backend, key: str) -> bool:
    try:
        return bool(backend.storage.get(key))
    except ClientError:
        return False


def use_everything(client: TestClient) -> str:
    """Leave something behind in every table, and return the ID of a file."""
    file_id = upload(client, PICTURE)
    body = {"name": "Q3", "file_id": file_id, "recipients": ["Amit", "Maria"]}
    campaign = client.post("/v1/campaigns", json=body, headers={"Idempotency-Key": "x"}).json()
    leak = client.post(f"/v1/campaigns/{campaign['id']}/trace", files={"file": PICTURE})
    assert finished(client, leak)["status"] == "done"
    return file_id


def test_guests_can_try_everything_without_signing_up(guest: TestClient) -> None:
    use_everything(guest)

    assert len(guest.get("/v1/campaigns").json()["items"]) == 1


def test_a_guest_token_is_valid_as_long_as_the_account(client: TestClient) -> None:
    answer = client.post("/v1/auth/guest").json()

    assert answer["expires_in"] == 24 * 60 * 60


def test_guests_and_everything_they_left_disappear_after_a_day(
    guest: TestClient, alice: TestClient, backend: Backend
) -> None:
    use_everything(guest)
    use_everything(alice)
    everything = (User, File, Campaign, Job, AuditLog, IdempotencyKey)
    with backend.sessions.begin() as session:
        keys = [file.storage_key for file in session.query(File)]
    look_after(backend)
    assert count(backend, User) == [2]

    with backend.sessions.begin() as session:
        session.execute(
            update(User)
            .where(User.expires_at.is_not(None))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    before = count(backend, *everything)
    look_after(backend)

    after = count(backend, *everything)
    assert count(backend, User) == [1]
    # Alice did the same things, plus registering and logging in, so half of the rest is left.
    assert after[1:4] == [number // 2 for number in before[1:4]]
    assert guest.get("/v1/campaigns").status_code == 401
    assert len(alice.get("/v1/campaigns").json()["items"]) == 1
    assert sum(is_stored(backend, key) for key in keys) == len(keys) // 2


def test_guests_get_less_space(guest: TestClient, backend: Backend) -> None:
    small = backend.settings.model_copy(update={"max_guest_bytes": int(1.5 * len(PICTURE))})
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(backend.__dict__, "settings", small)
        upload(guest, PICTURE)
        full = guest.post("/v1/files", files={"file": PICTURE})

    assert (full.status_code, error_of(full)) == (409, "storage_full")


def test_guests_cannot_fill_up_the_server_together(
    client: TestClient, guest: TestClient, backend: Backend
) -> None:
    upload(guest, PICTURE)
    small = backend.settings.model_copy(update={"max_bytes_of_all_guests": len(PICTURE)})
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(backend.__dict__, "settings", small)
        refused = client.post("/v1/auth/guest")

    assert (refused.status_code, error_of(refused)) == (503, "demo_full")


def test_creating_guests_is_slowed_down(client: TestClient) -> None:
    codes = [client.post("/v1/auth/guest").status_code for _ in range(12)]

    assert codes == [201] * 10 + [429] * 2


def test_nobody_can_use_up_the_space_of_all_guests_alone(
    client: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    answers = []
    for minute in range(6):
        monkeypatch.setattr(time, "time", lambda minute=minute: now + 120 * minute)
        answers += [client.post("/v1/auth/guest") for _ in range(10)]

    assert [answer.status_code for answer in answers] == [201] * 40 + [429] * 20
    advice = answers[-1].json()["error"]["message"]
    assert re.fullmatch(r"Too many requests. Try again in \d+ (hours|minutes|seconds)\.", advice)
    settings = backend.settings
    assert 40 * settings.max_guest_bytes < settings.max_bytes_of_all_guests


def test_nobody_can_log_in_as_a_guest(client: TestClient, guest: TestClient) -> None:
    for email in ("", "None", "null"):
        response = client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
        assert response.status_code in (401, 422)
    refused = guest.post("/v1/api-keys", json={"name": "Forever"})
    assert (refused.status_code, error_of(refused)) == (403, "login_required")


def test_an_account_can_be_deleted_with_everything_in_it(
    alice: TestClient, bob: TestClient, backend: Backend
) -> None:
    use_everything(alice)
    file_id = use_everything(bob)
    key = alice.post("/v1/api-keys", json={"name": "Build server"}).json()["key"]
    program = TestClient(alice.app, headers={"Authorization": f"Bearer {key}"})
    assert error_of(program.delete("/v1/account")) == "login_required"

    assert alice.delete("/v1/account").status_code == 204

    assert alice.get("/v1/campaigns").status_code == 401
    assert program.get("/v1/campaigns").status_code == 401
    assert bob.get(f"/v1/files/{file_id}/content").content == PICTURE
    assert count(backend, User, Campaign) == [1, 1]
    body = {"email": "alice@example.com", "password": PASSWORD}
    fresh = TestClient(create_app(backend), client=("192.0.2.9", 1))
    assert fresh.post("/v1/auth/login", json=body).status_code == 401
    assert fresh.post("/v1/auth/register", json=body).status_code == 201
