"""Put the API together. Start it with: uvicorn --factory service.api.app:create_app"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from kombu.exceptions import OperationalError as QueueError
from redis.exceptions import RedisError
from sqlalchemy.exc import OperationalError as DatabaseError
from starlette.exceptions import HTTPException

from service import logs
from service.api import accounts, audit, campaigns, files, jobs, stego
from service.api.middleware import AddHeaders, LimitSize, Observe
from service.api.uploads import Room
from service.backend import Backend
from service.errors import ServiceError
from service.settings import Settings

_log = logging.getLogger(__name__)

_DESCRIPTION = """
Hides encrypted messages in images, looks for hidden data, and finds out which copy of a
confidential image was leaked.

Anything that takes longer than a moment is a **job**: you get its ID at once and ask
`GET /v1/jobs/{id}` until it is done.
"""

_CODES = {404: "not_found", 405: "method_not_allowed", 413: "too_large"}


def create_app(backend: Backend | None = None) -> FastAPI:
    if backend is None:  # The real thing, not a test.
        logs.configure()
        backend = Backend.connect(Settings())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        backend.close()

    app = FastAPI(title="steg-platform", description=_DESCRIPTION, version="1", lifespan=lifespan)
    app.state.backend = backend
    app.state.room = Room(backend.settings.max_arriving_bytes)
    app.add_middleware(LimitSize, max_upload_bytes=2 * backend.settings.max_upload_bytes)
    app.add_middleware(AddHeaders)
    app.add_middleware(Observe)
    for part in (accounts, files, stego, campaigns, jobs, audit):
        app.include_router(part.router)

    app.exception_handler(ServiceError)(_on_expected_failure)
    app.exception_handler(RequestValidationError)(_on_invalid_request)
    app.exception_handler(HTTPException)(_on_http_error)
    for outage in (DatabaseError, RedisError, QueueError, BotoCoreError, ClientError):
        app.exception_handler(outage)(_on_outage)
    app.exception_handler(Exception)(_on_bug)
    return app


def _error(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status, headers)


def _on_expected_failure(_: Request, error: ServiceError) -> JSONResponse:
    return _error(error.status, error.code, error.message, dict(error.headers or {}))


def _on_invalid_request(_: Request, error: RequestValidationError) -> JSONResponse:
    """Say which field is wrong, but never repeat its value. It might be a password."""
    problems = []
    for problem in error.errors():
        field = ".".join(str(part) for part in problem["loc"][1:])
        text = problem["msg"].removeprefix("Value error, ")
        problems.append(f"{field}: {text}" if field else text)
    return _error(422, "invalid_request", "; ".join(problems))


def _on_http_error(_: Request, error: HTTPException) -> JSONResponse:
    code = _CODES.get(error.status_code, "invalid_request")
    return _error(error.status_code, code, error.detail, dict(error.headers or {}))


def _on_outage(request: Request, error: Exception) -> JSONResponse:
    _log.error("%s %s failed: %s", request.method, request.url.path, type(error).__name__)
    message = "The service is not available right now. Try again in a minute."
    return _error(503, "unavailable", message, {"Retry-After": "60"})


def _on_bug(_: Request, error: Exception) -> JSONResponse:
    """Keep the details for the log, but give the user something to refer to."""
    request_id = logs.request_id.get() or ""
    _log.error("Unexpected error", extra={"error": logs.describe(error)})
    message = f"Something went wrong on our side. If you report it, mention {request_id}."
    return _error(500, "internal_error", message, {"X-Request-ID": request_id})
