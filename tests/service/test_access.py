"""Rules that hold for every endpoint, including those that somebody adds later."""

import re
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.jpegs import jpeg_bytes, scene
from tests.service.conftest import error_of

OPEN_TO_EVERYBODY = {"/v1/auth/register", "/v1/auth/login", "/v1/auth/guest", "/healthz"}


def endpoints(client: TestClient) -> Iterator[tuple[str, str]]:
    description: dict[str, Any] = client.get("/openapi.json").json()
    for path, methods in description["paths"].items():
        for method in methods:
            yield method.upper(), path


def test_everything_needs_an_account_except_for_getting_one(client: TestClient) -> None:
    checked = 0
    for method, path in endpoints(client):
        if path not in OPEN_TO_EVERYBODY:
            response = client.request(method, re.sub(r"{\w+}", str(uuid4()), path))
            assert (method, path, response.status_code) == (method, path, 401)
            checked += 1
    assert checked >= 20


def test_unknown_ids_are_not_found_anywhere(alice: TestClient) -> None:
    picture = {"file": jpeg_bytes(scene(64, 48))}
    checked = 0
    for method, path in endpoints(alice):
        if "{" in path:
            url = re.sub(r"{\w+}", str(uuid4()), path)
            response = alice.request(method, url, files=picture if method == "POST" else None)
            assert (method, path, response.status_code) == (method, path, 404)
            assert error_of(response) == "not_found"
            checked += 1
    assert checked >= 10


def test_ids_that_make_no_sense_are_refused(alice: TestClient) -> None:
    for item_id in ("1", "' OR 1=1 --", "..%2F..%2Fetc%2Fpasswd", "null"):
        response = alice.get(f"/v1/campaigns/{item_id}")
        assert response.status_code in (404, 422)
        error_of(response)
