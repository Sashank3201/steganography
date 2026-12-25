import time
from collections.abc import Callable
from datetime import timedelta
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from service.api.app import create_app
from service.api.common import issue_token
from service.backend import Backend
from service.db.models import User
from service.errors import ServiceError
from service.limits import check_rate
from tests.service.conftest import PASSWORD, error_of

ALICE = {"email": "alice@example.com", "password": PASSWORD}


def everything_in(backend: Backend) -> str:
    """Return the contents of all tables as text, like somebody who stole the database."""
    with backend.engine.connect() as connection:
        tables = connection.scalars(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
        ).all()
        rows = [
            str(row)
            for table in tables
            for row in connection.execute(text(f"SELECT t::text FROM {table} t"))  # noqa: S608
        ]
    return "\n".join(rows)


def test_register_and_log_in(client: TestClient) -> None:
    registered = client.post("/v1/auth/register", json=ALICE)
    logged_in = client.post("/v1/auth/login", json=ALICE)

    assert registered.status_code == 201
    assert set(registered.json()) == {"id", "email", "created_at"}
    assert logged_in.status_code == 200
    token = logged_in.json()["access_token"]
    assert logged_in.json()["expires_in"] == 30 * 60
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/v1/audit-logs", headers=headers).status_code == 200


def test_the_email_address_is_not_case_sensitive(client: TestClient) -> None:
    client.post("/v1/auth/register", json=ALICE)

    again = client.post("/v1/auth/register", json=ALICE | {"email": "ALICE@Example.com"})
    login = client.post("/v1/auth/login", json=ALICE | {"email": "Alice@example.COM"})

    assert (again.status_code, error_of(again)) == (409, "email_taken")
    assert login.status_code == 200


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"email": "alice@example.com", "password": "too short"}, "weak_password"),
        ({"email": "not an address", "password": PASSWORD}, "invalid_request"),
        ({"email": "alice@example.com"}, "invalid_request"),
        ({"email": "alice@example.com", "password": "x" * 2000}, "invalid_request"),
        (ALICE | {"admin": True}, "invalid_request"),
    ],
)
def test_bad_registrations_are_refused(
    client: TestClient, body: dict[str, object], code: str
) -> None:
    response = client.post("/v1/auth/register", json=body)

    assert (response.status_code, error_of(response)) == (422, code)


def test_errors_never_repeat_what_was_sent(client: TestClient) -> None:
    for secret in ("hunter2", "y" * 2000):
        response = client.post("/v1/auth/register", json={"email": 5, "password": secret})
        assert response.status_code == 422
        assert secret not in response.text
    broken = client.post("/v1/auth/login", content=b'{"password": "hunter2", ')
    assert broken.status_code == 422
    assert "hunter2" not in broken.text


def test_a_wrong_password_and_an_unknown_address_look_the_same(client: TestClient) -> None:
    client.post("/v1/auth/register", json=ALICE)

    wrong = client.post("/v1/auth/login", json=ALICE | {"password": "wrong horse battery"})
    unknown = client.post("/v1/auth/login", json=ALICE | {"email": "eve@example.com"})

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def forged(claims: dict[str, object], key: bytes, algorithm: str = "HS256") -> str:
    return jwt.encode(claims, key, algorithm=algorithm)


def test_only_genuine_and_fresh_tokens_are_accepted(client: TestClient, backend: Backend) -> None:
    client.post("/v1/auth/register", json=ALICE)
    with backend.sessions.begin() as session:
        someone = str(session.query(User).one().id)
    later = int(time.time()) + 1000
    tokens = {
        "expired": issue_token(backend.keys, uuid4(), timedelta(seconds=-1)),
        "wrong key": forged({"sub": someone, "exp": later, "aud": "steg-api"}, bytes(32)),
        "no signature": jwt.encode(
            {"sub": someone, "exp": later, "aud": "steg-api"}, "", algorithm="none"
        ),
        "never expires": forged({"sub": someone, "aud": "steg-api"}, backend.keys.tokens),
        "for another service": forged(
            {"sub": someone, "exp": later, "aud": "other"}, backend.keys.tokens
        ),
        "nonsense": "abc",
        "unknown API key": "steg_" + "a" * 43,
    }

    for name, token in tokens.items():
        response = client.get("/v1/audit-logs", headers={"Authorization": f"Bearer {token}"})
        assert (name, response.status_code) == (name, 401)
        assert error_of(response) == "not_authenticated"
    assert client.get("/v1/audit-logs").status_code == 401


def test_an_api_key_works_until_it_is_revoked(alice: TestClient, client: TestClient) -> None:
    created = alice.post("/v1/api-keys", json={"name": "Build server"}).json()
    program = {"Authorization": f"Bearer {created['key']}"}

    assert client.get("/v1/audit-logs", headers=program).status_code == 200
    listed = alice.get("/v1/api-keys").json()["items"]
    assert [key["name"] for key in listed] == ["Build server"]
    assert created["key"].startswith(listed[0]["prefix"])
    assert listed[0]["last_used_at"] is not None
    assert "key" not in listed[0]

    assert alice.delete(f"/v1/api-keys/{created['id']}").status_code == 204
    assert alice.delete(f"/v1/api-keys/{created['id']}").status_code == 204
    assert client.get("/v1/audit-logs", headers=program).status_code == 401
    assert alice.get("/v1/api-keys").json()["items"][0]["revoked_at"] is not None


def test_an_api_key_cannot_create_or_revoke_keys(alice: TestClient, client: TestClient) -> None:
    created = alice.post("/v1/api-keys", json={"name": "Build server"}).json()
    program = {"Authorization": f"Bearer {created['key']}"}

    for response in (
        client.post("/v1/api-keys", json={"name": "Another"}, headers=program),
        client.get("/v1/api-keys", headers=program),
        client.delete(f"/v1/api-keys/{created['id']}", headers=program),
    ):
        assert (response.status_code, error_of(response)) == (403, "login_required")


def test_a_stolen_database_contains_no_usable_secrets(alice: TestClient, backend: Backend) -> None:
    key = alice.post("/v1/api-keys", json={"name": "Build server"}).json()["key"]

    stolen = everything_in(backend)

    assert "Build server" in stolen
    assert PASSWORD not in stolen
    assert key not in stolen
    assert key[12:] not in stolen


def test_guessing_passwords_is_slowed_down(client: TestClient) -> None:
    client.post("/v1/auth/register", json=ALICE)
    wrong = ALICE | {"password": "wrong horse battery"}

    codes = [client.post("/v1/auth/login", json=wrong).status_code for _ in range(12)]

    assert codes == [401] * 10 + [429] * 2
    blocked = client.post("/v1/auth/login", json=ALICE)
    assert error_of(blocked) == "too_many_requests"
    assert 0 < int(blocked.headers["Retry-After"]) <= 60


def test_one_attacker_cannot_lock_somebody_out(backend: Backend) -> None:
    attacker, alice = (
        TestClient(create_app(backend), client=(ip, 1234)) for ip in ("192.0.2.1", "192.0.2.2")
    )
    alice.post("/v1/auth/register", json=ALICE)

    for _ in range(20):
        attacker.post("/v1/auth/login", json=ALICE | {"password": "wrong horse battery"})

    assert alice.post("/v1/auth/login", json=ALICE).status_code == 200


def test_requests_are_limited_over_any_minute(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even around the turn of a minute, where simple counters allow twice as many."""
    now = 0.0
    monkeypatch.setattr("service.limits.time.time", lambda: now)

    def allowed() -> int:
        count = 0
        for _ in range(100):
            try:
                check_rate(backend.redis, "test", "somebody", 30, 60)
            except ServiceError:
                continue
            count += 1
        return count

    now = 600_059.0
    assert allowed() == 30
    now += 2  # The next minute has begun, but only two seconds have passed.
    assert allowed() <= 1
    now += 30
    assert 10 <= allowed() <= 20
    now += 120
    assert allowed() == 30


def test_the_audit_log_shows_what_happened_page_by_page(
    alice: TestClient, client: TestClient
) -> None:
    client.post("/v1/auth/login", json=ALICE | {"password": "wrong horse battery"})
    for number in range(3):
        alice.post("/v1/api-keys", json={"name": f"Key {number}"})

    actions, cursor = [], None
    while True:
        page = alice.get(
            "/v1/audit-logs", params={"limit": 2} | ({"cursor": cursor} if cursor else {})
        )
        actions += [entry["action"] for entry in page.json()["items"]]
        assert len(page.json()["items"]) <= 2
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break

    assert actions == [
        *["api_key.created"] * 3,
        "login.failed",
        "login.succeeded",
        "account.registered",
    ]
    assert page.json()["items"][-1]["ip"] == "testclient"


@pytest.mark.parametrize("cursor", ["nonsense", "AAAA", "é", "MjAyNi0wMS0wMSB4"])
def test_invalid_cursors_are_refused(alice: TestClient, cursor: str) -> None:
    response = alice.get("/v1/audit-logs", params={"cursor": cursor})

    assert (response.status_code, error_of(response)) == (422, "invalid_cursor")


def test_nobody_sees_or_revokes_the_keys_of_others(alice: TestClient, bob: TestClient) -> None:
    key = alice.post("/v1/api-keys", json={"name": "Private"}).json()

    assert bob.get("/v1/api-keys").json()["items"] == []
    refused = bob.delete(f"/v1/api-keys/{key['id']}")
    assert (refused.status_code, error_of(refused)) == (404, "not_found")
    assert refused.json() == bob.delete(f"/v1/api-keys/{uuid4()}").json()
    assert alice.get("/v1/api-keys").json()["items"][0]["revoked_at"] is None


def test_the_service_reports_its_health(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.get("/healthz").json() == {"database": "ok", "queue": "ok"}

    def fail() -> None:
        raise ConnectionError

    monkeypatch.setattr(client.app.state.backend.redis, "ping", fail)  # type: ignore[attr-defined]
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"database": "ok", "queue": "unreachable"}


def test_unknown_paths_and_methods_give_errors_of_the_same_shape(client: TestClient) -> None:
    assert error_of(client.get("/v1/nothing")) == "not_found"
    assert error_of(client.get("/v1/auth/login")) == "method_not_allowed"


def test_a_bug_reveals_nothing(backend: Backend, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise ValueError("a secret detail")

    monkeypatch.setattr("service.api.accounts.check_rate", fail)
    client = TestClient(create_app(backend), raise_server_exceptions=False)

    response = client.post("/v1/auth/login", json=ALICE)

    assert (response.status_code, error_of(response)) == (500, "internal_error")
    assert "secret" not in response.text


def test_answers_are_neither_cached_nor_guessed_about(client: TestClient) -> None:
    headers = client.get("/healthz").headers

    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_large_requests_are_cut_off(client: TestClient) -> None:
    body = {"email": "a@example.com", "password": "x" * 3_000_000}

    response = client.post("/v1/auth/login", json=body)

    assert (response.status_code, error_of(response)) == (413, "too_large")


def test_two_people_cannot_register_the_same_address_at_once(
    client: TestClient, sign_up: Callable[[str], TestClient]
) -> None:
    sign_up("carol@example.com")

    body = {"email": "carol@example.com", "password": PASSWORD}
    assert error_of(client.post("/v1/auth/register", json=body)) == "email_taken"
