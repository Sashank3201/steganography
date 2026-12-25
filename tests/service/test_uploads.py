import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from service.api.uploads import Room
from service.errors import ServiceError
from tests.jpegs import jpeg_bytes, landscape
from tests.service.conftest import error_of

PICTURE = jpeg_bytes(landscape(200, 160))


def test_a_file_is_only_read_after_checking_who_sends_it(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read(self: Request, **_: object) -> None:
        pytest.fail("A stranger's file was read.")

    monkeypatch.setattr(Request, "form", read)
    for path in ("/v1/files", "/v1/campaigns/00000000-0000-0000-0000-000000000000/trace"):
        for headers in ({}, {"Authorization": "Bearer made-up"}):
            answer = client.post(path, files={"file": PICTURE}, headers=headers)
            assert (answer.status_code, error_of(answer)) == (401, "not_authenticated")


def test_a_form_without_a_file_is_refused(alice: TestClient) -> None:
    forms: list[dict[str, Any]] = [{"files": {"image": PICTURE}}, {"data": {"file": "text"}}, {}]
    for form in forms:
        answer = alice.post("/v1/files", **form)
        assert (answer.status_code, error_of(answer)) == (422, "invalid_request")


def test_the_documentation_still_knows_the_file(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    for path in ("/v1/files", "/v1/campaigns/{campaign_id}/trace"):
        body = paths[path]["post"]["requestBody"]
        assert "file" in body["content"]["multipart/form-data"]["schema"]["properties"]


def run(story: Callable[[Room], Awaitable[None]], patience: float = 5) -> None:
    async def tell() -> None:
        room = Room(100, patience)
        await asyncio.wait_for(story(room), 5)
        async with room.reserve(100):  # In the end, everything is free again.
            pass

    asyncio.run(tell())


def test_uploads_wait_until_there_is_room() -> None:
    async def story(room: Room) -> None:
        order = []

        async def upload(name: str, size: int) -> None:
            async with room.reserve(size):
                order.append(f"{name} starts")
                await asyncio.sleep(0.01)
                order.append(f"{name} ends")

        await asyncio.gather(upload("big", 70), upload("second", 70), upload("small", 30))
        # The small one fits next to the big one. The second big one has to wait.
        assert order.index("small starts") < order.index("big ends")
        assert order.index("second starts") > order.index("big ends")

    run(story)


def test_nobody_waits_forever() -> None:
    async def story(room: Room) -> None:
        async with room.reserve(70):
            with pytest.raises(ServiceError) as refused:
                async with room.reserve(70):
                    pytest.fail("There is no room.")
        assert (refused.value.status, refused.value.code) == (503, "busy")

    run(story, patience=0.01)


def test_whoever_leaves_early_gives_the_room_back() -> None:
    async def story(room: Room) -> None:
        async def upload() -> None:
            async with room.reserve(70):
                await asyncio.sleep(60)

        running, waiting = asyncio.create_task(upload()), asyncio.create_task(upload())
        await asyncio.sleep(0.01)
        waiting.cancel()
        running.cancel()
        await asyncio.gather(running, waiting, return_exceptions=True)

    run(story)


def test_an_upload_can_never_be_larger_than_the_room() -> None:
    async def story(room: Room) -> None:
        async with room.reserve(1000):  # It simply gets all of it.
            pass

    run(story)
