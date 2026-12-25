"""Receive files without letting them take over the machine."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, Request
from starlette.datastructures import UploadFile

from service.api.common import AccountDep, BackendDep
from service.errors import ServiceError


class Room:
    """The memory for files that arrive at the same time.

    Until a file is stored, it is kept in memory several times. Without a limit for all files
    together, forty people with large pictures would be enough to bring down the API. Whoever finds
    no room waits. Meanwhile nothing is read, so the sender simply sends more slowly.
    """

    def __init__(self, size: int, patience: float = 30) -> None:
        self._size = self._free = size
        self._patience = patience
        self._changed = asyncio.Condition()

    @asynccontextmanager
    async def reserve(self, size: int) -> AsyncIterator[None]:
        size = min(size, self._size)
        async with self._changed:
            fits = self._changed.wait_for(lambda: size <= self._free)
            try:
                await asyncio.wait_for(fits, self._patience)
            except TimeoutError:
                message = "Too many files are arriving right now. Please try again in a minute."
                raise ServiceError(503, "busy", message, headers={"Retry-After": "60"}) from None
            self._free -= size
        try:
            yield
        finally:
            async with self._changed:
                self._free += size
                self._changed.notify_all()


async def _receive(request: Request, _: AccountDep, backend: BackendDep) -> AsyncIterator[bytes]:
    """Read the file, but only after checking who sends it.

    An UploadFile in the parameters of an endpoint would do it the other way round.
    """
    largest = 2 * backend.settings.max_upload_bytes
    size = int(request.headers.get("Content-Length", largest))
    room: Room = request.app.state.room
    async with room.reserve(size):
        async with request.form(max_files=1, max_fields=10) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile):
                message = 'Send the image in a form (multipart/form-data), in the field "file".'
                raise ServiceError(422, "invalid_request", message)
            content = await file.read()
        yield content  # By now, the temporary copy is gone.


UploadDep = Annotated[bytes, Depends(_receive)]

_FILE = {"type": "string", "format": "binary", "contentMediaType": "application/octet-stream"}
_FORM = {"type": "object", "properties": {"file": _FILE}, "required": ["file"]}
UPLOAD_DOCS: dict[str, Any] = {
    "requestBody": {"content": {"multipart/form-data": {"schema": _FORM}}, "required": True}
}
"""What FastAPI would write into the documentation by itself."""
