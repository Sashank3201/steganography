"""Let clients repeat a request without doing the work twice.

If the connection breaks, a client cannot know whether its request arrived. With an
Idempotency-Key header it can simply send it again: the second time, it gets the first answer.
"""

import hmac
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from service.api.common import Account
from service.api.schemas import Answer
from service.backend import Backend
from service.db.models import IdempotencyKey
from service.errors import ServiceError


@dataclass(frozen=True)
class Attempt:
    """What a request asks for, to notice if the same key is used for something else."""

    key: str
    parts: tuple[bytes, ...]

    def with_file(self, content: bytes) -> "Attempt":
        return replace(self, parts=(*self.parts, content))


async def get_attempt(
    request: Request,
    idempotency_key: Annotated[
        str | None,
        Header(
            min_length=1,
            max_length=255,
            description="Any text that is new for every request, such as a UUID. If you send the "
            "same request with the same key again, you get the same answer, and nothing is done "
            "twice. Keys are remembered for a day.",
        ),
    ] = None,
) -> Attempt | None:
    if idempotency_key is None:
        return None
    is_upload = request.headers.get("content-type", "").startswith("multipart/form-data")
    body = b"" if is_upload else await request.body()  # Uploads are added by with_file().
    return Attempt(idempotency_key, (request.method.encode(), request.url.path.encode(), body))


AttemptDep = Annotated[Attempt | None, Depends(get_attempt)]


def answer_once[A: Answer](
    backend: Backend,
    account: Account,
    attempt: Attempt | None,
    kind: type[A],
    create: Callable[[Session], A],
) -> A:
    """Do something in one transaction, unless the same request was already answered."""
    with backend.sessions.begin() as session:
        if attempt is None:
            return create(session)

        fingerprint = backend.keys.fingerprint(*attempt.parts)
        entry = {"owner_id": account.id, "key": attempt.key}
        # If the same request is being answered at this very moment, the database makes this
        # one wait here until the other one is finished. No further locking is needed.
        is_first = session.scalar(
            insert(IdempotencyKey)
            .values(**entry, fingerprint=fingerprint)
            .on_conflict_do_nothing()
            .returning(IdempotencyKey.key)
        )
        known = session.get_one(IdempotencyKey, (account.id, attempt.key))
        if is_first is not None:
            answer = create(session)
            known.answer = answer.model_dump(mode="json")
            return answer
        if not hmac.compare_digest(known.fingerprint, fingerprint):
            message = "This Idempotency-Key was already used for a different request."
            raise ServiceError(422, "idempotency_key_reused", message)
        return kind.model_validate(known.answer)
