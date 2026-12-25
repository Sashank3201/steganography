"""Write the log as JSON, one line for every event, so that it can be searched by programs.

Every line about a request carries the request's ID, and so does every line about a job that the
request started, even though that job runs in another process on another machine.
"""

import json
import logging
import sys
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
job_id: ContextVar[str | None] = ContextVar("job_id", default=None)

# What every log record has. Everything else was added by whoever wrote the line.
_STANDARD = {*vars(logging.makeLogRecord({})), "message", "asctime", "taskName", "color_message"}

# These repeat what our own lines say, but without the IDs.
_REDUNDANT = ("uvicorn.access", "celery.worker.strategy", "celery.app.trace")


def describe(error: BaseException) -> str:
    """Tell what kind of error it was and where it happened, but not what it says.

    The text of an error often quotes the value that caused it, and that may be a password.
    """
    return f"{type(error).__name__}\n" + "".join(traceback.format_tb(error.__traceback__))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "message": record.getMessage(),
            "logger": record.name,
            "request_id": request_id.get(),
            "job_id": job_id.get(),
        }
        line |= {name: value for name, value in vars(record).items() if name not in _STANDARD}
        if record.exc_info and record.exc_info[1]:
            line["error"] = describe(record.exc_info[1])
        return json.dumps(
            {name: value for name, value in line.items() if value is not None}, default=str
        )


def configure() -> None:
    """Send everything through one handler, including what the libraries have to say."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.root.handlers = [handler]
    logging.root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "celery", "celery.task"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    for name in _REDUNDANT:
        logging.getLogger(name).setLevel(logging.WARNING)
    # Unexpected errors are already logged by the API itself, with the request's ID.
    logging.getLogger("uvicorn.error").addFilter(
        lambda record: not record.getMessage().startswith("Exception in ASGI application")
    )
