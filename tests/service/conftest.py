"""The service is tested with a real database, queue and file storage.

Start them with: docker compose -f deploy/compose.dev.yaml up -d --wait
"""

import base64
import os
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

import service.api.accounts
from service.api.app import create_app
from service.backend import Backend
from service.db.connection import migrate
from service.db.models import Base
from service.settings import Settings
from service.worker.run import run

DATABASE = os.environ.get("STEG_TEST_DATABASE", "steg:test-only@127.0.0.1:55432")
REDIS = os.environ.get("STEG_TEST_REDIS", "127.0.0.1:56379")
STORAGE = os.environ.get("STEG_TEST_STORAGE", "127.0.0.1:58333")

PASSWORD = "correct horse battery"


@pytest.fixture(scope="session")
def settings(worker_id: str) -> Settings:
    """Give every test process its own database, so that they can run at the same time."""
    number = int(worker_id.removeprefix("gw")) + 1 if worker_id.startswith("gw") else 0
    name = f"steg_test_{number}"
    admin = create_engine(
        f"postgresql+psycopg://{DATABASE}/postgres",
        isolation_level="AUTOCOMMIT",
        connect_args={"connect_timeout": 5},
    )
    try:
        with admin.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            connection.execute(text(f"CREATE DATABASE {name}"))
    except OperationalError:
        message = "The test database is not running. See tests/service/conftest.py."
        if "CI" in os.environ:  # There, a skipped test would look like a passed one.
            pytest.fail(message)
        pytest.skip(message)
    finally:
        admin.dispose()
    return Settings.model_validate(
        {
            "master_key": base64.b64encode(bytes(range(32))).decode(),
            "database_url": f"postgresql+psycopg://{DATABASE}/{name}",
            "redis_url": f"redis://{REDIS}/{number}",
            "storage_url": f"http://{STORAGE}",
            "storage_access_key": "test-access",
            "storage_secret_key": "test-only-secret",
            "storage_bucket": f"steg-test-{number}",
        }
    )


@pytest.fixture(scope="session")
def shared_backend(settings: Settings) -> Iterator[Backend]:
    backend = Backend.connect(settings)
    migrate(backend.engine)
    backend.storage.prepare()
    yield backend
    backend.close()


@pytest.fixture
def backend(shared_backend: Backend, monkeypatch: pytest.MonkeyPatch) -> Backend:
    """Start every test with empty tables."""
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with shared_backend.engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    shared_backend.redis.flushdb()
    # Checking passwords is slow on purpose. In tests, it only costs time.
    fast = PasswordHasher(time_cost=1, memory_cost=64, parallelism=1)
    monkeypatch.setattr(service.api.accounts, "_hasher", fast)
    monkeypatch.setattr(service.api.accounts, "_nobodys_password", fast.hash("nobody"))
    return shared_backend


@pytest.fixture
def client(backend: Backend, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """A visitor who is not logged in. Jobs run at once instead of waiting for a worker."""
    monkeypatch.setattr("service.queue.send", lambda _, job_id, __: run(backend, job_id))
    monkeypatch.setattr("engine.crypto.ARGON2_ITERATIONS", 1)
    monkeypatch.setattr("engine.crypto.ARGON2_MEMORY_KIB", 64)
    return TestClient(create_app(backend))


@pytest.fixture
def sign_up(client: TestClient) -> Callable[[str], TestClient]:
    """Create an account and return a client that is logged in to it."""

    def create(email: str) -> TestClient:
        body = {"email": email, "password": PASSWORD}
        assert client.post("/v1/auth/register", json=body).status_code == 201
        token = client.post("/v1/auth/login", json=body).json()["access_token"]
        return TestClient(client.app, headers={"Authorization": f"Bearer {token}"})

    return create


@pytest.fixture
def alice(sign_up: Callable[[str], TestClient]) -> TestClient:
    return sign_up("alice@example.com")


@pytest.fixture
def bob(sign_up: Callable[[str], TestClient]) -> TestClient:
    return sign_up("bob@example.com")


def upload(client: TestClient, image: bytes) -> str:
    """Upload an image and return its ID."""
    response = client.post("/v1/files", files={"file": image})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def finished(client: TestClient, response: Any) -> dict[str, Any]:
    """Return the job that a request started. In tests, it is already finished."""
    assert response.status_code == 202, response.text
    job: dict[str, Any] = client.get(f"/v1/jobs/{response.json()['id']}").json()
    return job


def error_of(response: Any) -> str:
    """Return the code of an error, after checking that it has the shape all errors have."""
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["message"]
    return str(body["error"]["code"])
