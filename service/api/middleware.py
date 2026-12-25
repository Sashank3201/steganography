"""What applies to every request, before anything else looks at it."""

import logging
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from service import logs
from service.api.metrics import REQUESTS

_log = logging.getLogger(__name__)

_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")

# Requests consist of an image plus a few bytes around it, or of JSON with a message to hide.
_ENVELOPE = 10_000
MAX_JSON_BYTES = 2_000_000


class LimitSize:
    """Stop looking at a request as soon as it is too large, instead of filling up the memory.

    What is left of a refused request is still received, but thrown away. If we hung up in the
    middle, its sender would only see a broken connection instead of our answer.
    """

    def __init__(self, app: ASGIApp, max_upload_bytes: int) -> None:
        self._app = app
        self._max_upload_bytes = max_upload_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        is_upload = headers.get("content-type", "").startswith("multipart/form-data")
        limit = self._max_upload_bytes + _ENVELOPE if is_upload else MAX_JSON_BYTES
        received = 0
        more_to_come = "transfer-encoding" in headers or headers.get("content-length", "0") != "0"

        async def count() -> Message:
            nonlocal received, more_to_come
            message = await receive()
            # Count what really arrives. The Content-Length header may be missing or a lie.
            received += len(message.get("body", b""))
            more_to_come = message.get("more_body", False)
            return message

        async def limited() -> Message:
            message = await count()
            if received > limit:
                raise HTTPException(413, f"The limit is {limit:,} bytes.")
            return message

        async def answer(message: Message) -> None:
            while more_to_come and received <= self._max_upload_bytes + _ENVELOPE:
                await count()
            await send(message)

        await self._app(scope, limited, answer)


class Observe:
    """Give every request an ID, measure how long it takes, and write a line to the log."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        # Never take over an ID from outside. It could be used to forge or hide lines in the log.
        request_id = uuid.uuid4().hex
        logs.request_id.set(request_id)
        status, start = 500, time.perf_counter()

        async def observed(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self._app(scope, receive, observed)
        finally:
            seconds = time.perf_counter() - start
            # The pattern of the path, not the path itself. Strangers must not be able to create
            # any number of new names.
            pattern = getattr(scope.get("route"), "path", "other")
            method = scope["method"] if scope["method"] in _METHODS else "other"
            REQUESTS.labels(method, pattern, status).observe(seconds)
            if pattern not in ("/healthz", "/metrics"):  # They are asked for every few seconds.
                details = {
                    "path": scope["path"],
                    "status": status,
                    "seconds": round(seconds, 3),
                    "ip": scope["client"][0] if scope.get("client") else None,
                }
                _log.info("%s %s", method, pattern, extra=details)


class AddHeaders:
    """Keep answers out of caches, and stop browsers from guessing what kind of file they got."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Cache-Control"] = "no-store"
            await send(message)

        await self._app(scope, receive, with_headers)
