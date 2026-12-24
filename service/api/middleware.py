"""Protection that applies to every request, before anything else looks at it."""

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Requests consist of an image plus a few bytes around it, or of JSON with a message to hide.
_ENVELOPE = 10_000
MAX_JSON_BYTES = 2_000_000


class LimitSize:
    """Stop reading a request as soon as it is too large, instead of filling up the disk."""

    def __init__(self, app: ASGIApp, max_upload_bytes: int) -> None:
        self._app = app
        self._max_upload_bytes = max_upload_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        is_upload = Headers(scope=scope).get("content-type", "").startswith("multipart/form-data")
        limit = self._max_upload_bytes + _ENVELOPE if is_upload else MAX_JSON_BYTES
        received = 0

        async def limited() -> Message:
            nonlocal received
            message = await receive()
            # Count what really arrives. The Content-Length header may be missing or a lie.
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(413, f"The limit is {limit:,} bytes.")
            return message

        await self._app(scope, limited, send)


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
