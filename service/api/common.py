"""What most endpoints need: who is asking, the audit log, and lists split into pages."""

import base64
import binascii
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import ColumnElement, Select, func, or_, select, tuple_, update
from sqlalchemy.orm import Session

from service.api.schemas import ErrorAnswer
from service.backend import Backend
from service.db.models import ApiKey, AuditLog, Campaign, File, Job, User
from service.errors import ServiceError, not_found
from service.keys import Keys
from service.limits import check_rate

API_KEY_START = "steg_"
_AUDIENCE = "steg-api"
_REQUESTS_PER_MINUTE = 600

ERRORS: dict[int | str, dict[str, Any]] = {
    "4XX": {"model": ErrorAnswer},
    422: {"model": ErrorAnswer},
}


def get_backend(request: Request) -> Backend:
    backend: Backend = request.app.state.backend
    return backend


BackendDep = Annotated[Backend, Depends(get_backend)]


def get_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


IpDep = Annotated[str, Depends(get_ip)]


# Who is asking


@dataclass(frozen=True)
class Account:
    """Whoever sent a valid token or API key."""

    id: UUID
    is_guest: bool
    uses_api_key: bool


def issue_token(keys: Keys, user_id: UUID, lifetime: timedelta) -> str:
    now = datetime.now(UTC)
    claims = {"sub": str(user_id), "aud": _AUDIENCE, "iat": now, "exp": now + lifetime}
    return jwt.encode(claims, keys.tokens, algorithm="HS256")


def hash_api_key(key: str) -> bytes:
    """Hash an API key for storage.

    Unlike passwords, API keys are 256 random bits. Nobody can guess those, so a fast hash is
    enough, and it lets the database find the key directly.
    """
    return hashlib.sha256(key.encode()).digest()


def get_account(
    backend: BackendDep,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(HTTPBearer(auto_error=False, description="A login token or an API key.")),
    ],
) -> Account:
    """Accept a login token or an API key, both sent as "Authorization: Bearer ..."."""
    secret = credentials.credentials if credentials else ""
    account = (
        _from_api_key(backend, secret)
        if secret.startswith(API_KEY_START)
        else _from_token(backend, secret)
    )
    if account is None:
        raise ServiceError(
            401,
            "not_authenticated",
            "Send a valid login token or API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    check_rate(backend.redis, "requests", str(account.id), _REQUESTS_PER_MINUTE, 60)
    return account


def _from_token(backend: Backend, token: str) -> Account | None:
    try:
        claims = jwt.decode(
            token,
            backend.keys.tokens,
            algorithms=["HS256"],  # Never let the token itself choose how it is checked.
            audience=_AUDIENCE,
            options={"require": ["sub", "exp", "aud"]},
        )
    except jwt.InvalidTokenError:
        return None
    user_id = UUID(claims["sub"])
    with backend.sessions.begin() as session:
        # The token may outlive the account.
        is_guest = session.scalar(
            select(User.expires_at.is_not(None)).where(User.id == user_id, _still_exists())
        )
    return None if is_guest is None else Account(user_id, is_guest, uses_api_key=False)


def _from_api_key(backend: Backend, key: str) -> Account | None:
    now = datetime.now(UTC)
    with backend.sessions.begin() as session:
        found = session.scalar(
            select(ApiKey)
            .join(User)
            .where(
                ApiKey.key_hash == hash_api_key(key), ApiKey.revoked_at.is_(None), _still_exists()
            )
        )
        if found is None:
            return None
        if found.last_used_at is None or now - found.last_used_at > timedelta(minutes=1):
            session.execute(update(ApiKey).where(ApiKey.id == found.id).values(last_used_at=now))
        return Account(found.owner_id, is_guest=False, uses_api_key=True)


def _still_exists() -> ColumnElement[bool]:
    return or_(User.expires_at.is_(None), User.expires_at > func.now())


AccountDep = Annotated[Account, Depends(get_account)]


def get_person(account: AccountDep) -> Account:
    """Refuse API keys. A stolen key must not be able to do lasting damage."""
    if account.uses_api_key:
        raise ServiceError(403, "login_required", "This needs a login token, not an API key.")
    return account


PersonDep = Annotated[Account, Depends(get_person)]


def get_logged_in(account: PersonDep) -> Account:
    """Refuse guests, too. An API key would be useless after their account is deleted."""
    if account.is_guest:
        raise ServiceError(403, "login_required", "This needs an account with a password.")
    return account


LoggedInDep = Annotated[Account, Depends(get_logged_in)]


def owned[T: (ApiKey, Campaign, File, Job)](
    session: Session, kind: type[T], item_id: UUID, account: Account
) -> T:
    """Load something that belongs to this account, or raise "not found".

    Every endpoint that takes an ID goes through here. It gives the same answer for things that do
    not exist and for things of other people, so nobody can find out which IDs are in use.
    """
    item = session.scalar(select(kind).where(kind.id == item_id, kind.owner_id == account.id))
    if item is None:
        raise not_found("API key" if kind is ApiKey else kind.__name__.lower())
    return item


# The audit log


def record(
    session: Session,
    action: str,
    ip: str,
    actor_id: UUID | None,
    target: ApiKey | Campaign | File | Job | None = None,
) -> None:
    """Write to the audit log, in the same transaction as the action itself."""
    session.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            target_type=target.__tablename__.removesuffix("s") if target else None,
            target_id=target.id if target else None,
            ip=ip,
        )
    )


# Lists


@dataclass(frozen=True)
class Paging:
    limit: int
    cursor: str | None


def get_paging(
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> Paging:
    return Paging(limit, cursor)


PagingDep = Annotated[Paging, Depends(get_paging)]


def page(session: Session, query: Select[Any], kind: Any, paging: Paging) -> dict[str, Any]:
    """Return one page of a list, newest first.

    The cursor names the last item of the previous page instead of a page number. New items at
    the start of the list therefore never shift anything, and late pages are as fast as early ones.
    """
    if paging.cursor is not None:
        query = query.where(tuple_(kind.created_at, kind.id) < _read_cursor(paging.cursor, kind))
    query = query.order_by(kind.created_at.desc(), kind.id.desc()).limit(paging.limit + 1)
    items = list(session.scalars(query))
    more = len(items) > paging.limit
    items = items[: paging.limit]
    return {"items": items, "next_cursor": _write_cursor(items[-1]) if more else None}


def _write_cursor(item: Any) -> str:
    return base64.urlsafe_b64encode(f"{item.created_at.isoformat()} {item.id}".encode()).decode()


def _read_cursor(cursor: str, kind: Any) -> Any:
    try:
        created_at, item_id = base64.urlsafe_b64decode(cursor).decode().split(" ")
        return tuple_(datetime.fromisoformat(created_at), kind.id.type.python_type(item_id))
    except (binascii.Error, ValueError):
        raise ServiceError(422, "invalid_cursor", "This cursor is not valid.") from None
