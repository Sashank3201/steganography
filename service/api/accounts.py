"""Accounts, logging in, and API keys for programs."""

import secrets
import threading
from datetime import UTC, datetime
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from engine.crypto import check_password_strength
from engine.errors import WeakPasswordError
from service import accounts
from service.api.common import (
    API_KEY_START,
    ERRORS,
    BackendDep,
    IpDep,
    LoggedInDep,
    PagingDep,
    PersonDep,
    hash_api_key,
    issue_token,
    owned,
    page,
    record,
)
from service.api.schemas import (
    ApiKeyAnswer,
    ApiKeyRequest,
    Credentials,
    Json,
    NewApiKeyAnswer,
    Page,
    TokenAnswer,
    UserAnswer,
)
from service.db.models import ApiKey, File, User
from service.errors import ServiceError, from_engine
from service.limits import check_rate

router = APIRouter(prefix="/v1", tags=["Accounts"], responses=ERRORS)

# This one stops attackers who use many addresses. It is higher, because otherwise a single
# attacker could use up all attempts of an account and lock its owner out.
_ATTEMPTS_PER_ACCOUNT = 30

# Argon2id with the settings that RFC 9106 recommends. Each check needs 64 MiB of memory, so only
# a few may run at the same time. Otherwise, a flood of logins could use up all of it.
_hasher = PasswordHasher()
_hashing = threading.BoundedSemaphore(4)

# Checked when somebody logs in with an unknown address. If those attempts were answered faster,
# anybody could find out who has an account here.
_nobodys_password = _hasher.hash(secrets.token_hex())


@router.post("/auth/register", status_code=201)
def register(body: Credentials, backend: BackendDep, ip: IpDep) -> UserAnswer:
    """Create an account. The password needs at least 12 characters."""
    check_rate(backend.redis, "register", ip, backend.settings.attempts_per_minute, 60)
    password = body.password.get_secret_value()
    try:
        check_password_strength(password)
    except WeakPasswordError as error:
        raise from_engine(error) from None
    with _hashing:
        user = User(email=body.email, password_hash=_hasher.hash(password))
    try:
        with backend.sessions.begin() as session:
            session.add(user)
            session.flush()
            record(session, "account.registered", ip, user.id)
            session.refresh(user)
    except IntegrityError:
        message = "There already is an account with this email address."
        raise ServiceError(409, "email_taken", message) from None
    return UserAnswer.model_validate(user)


@router.post("/auth/guest", status_code=201)
def create_guest(backend: BackendDep, ip: IpDep) -> TokenAnswer:
    """Try the service without signing up. The account and everything in it lasts for a day."""
    limit = backend.settings.attempts_per_minute
    check_rate(backend.redis, "guest", ip, limit, 60)
    # Nobody may fill up the space of all guests alone and shut out everybody else for a day.
    check_rate(backend.redis, "guests of a day", ip, 4 * limit, 24 * 60 * 60)
    lifetime = backend.settings.guest_lifetime
    with backend.sessions.begin() as session:
        used = session.scalar(
            select(func.sum(File.size_bytes)).join(User).where(User.expires_at.is_not(None))
        )
        if (used or 0) >= backend.settings.max_bytes_of_all_guests:
            message = "Too many people are trying this right now. Please come back in an hour."
            raise ServiceError(503, "demo_full", message, headers={"Retry-After": "3600"})
        guest = User(expires_at=datetime.now(UTC) + lifetime)
        session.add(guest)
        session.flush()
        record(session, "guest.created", ip, guest.id)
    return TokenAnswer(
        access_token=issue_token(backend.keys, guest.id, lifetime),
        expires_in=int(lifetime.total_seconds()),
    )


@router.post("/auth/login")
def login(body: Credentials, backend: BackendDep, ip: IpDep) -> TokenAnswer:
    """Get a token that is valid for a short time. Send it as `Authorization: Bearer ...`."""
    check_rate(backend.redis, "login", ip, backend.settings.attempts_per_minute, 60)
    check_rate(backend.redis, "login", body.email, _ATTEMPTS_PER_ACCOUNT, 60)
    with backend.sessions.begin() as session:
        user = session.scalar(select(User).where(User.email == body.email))
    try:
        with _hashing:
            _hasher.verify(
                (user.password_hash if user else None) or _nobodys_password,
                body.password.get_secret_value(),
            )
        correct = user is not None
    except VerificationError:
        correct = False

    actor_id = user.id if user else None
    with backend.sessions.begin() as session:
        record(session, "login.succeeded" if correct else "login.failed", ip, actor_id)
    if user is None or not correct:
        raise ServiceError(401, "wrong_credentials", "Wrong email address or password.")
    lifetime = backend.settings.token_lifetime
    return TokenAnswer(
        access_token=issue_token(backend.keys, user.id, lifetime),
        expires_in=int(lifetime.total_seconds()),
    )


@router.delete("/account", status_code=204)
def delete_account(account: PersonDep, backend: BackendDep) -> None:
    """Delete your account and everything in it: files, campaigns, keys and the audit log."""
    accounts.remove(backend, account.id)


@router.post("/api-keys", status_code=201)
def create_api_key(
    body: ApiKeyRequest, account: LoggedInDep, backend: BackendDep, ip: IpDep
) -> NewApiKeyAnswer:
    """Create a key for a program. It is shown only once, because only its hash is stored."""
    key = API_KEY_START + secrets.token_urlsafe(32)
    api_key = ApiKey(
        owner_id=account.id,
        name=body.name,
        prefix=key[: len(API_KEY_START) + 6],
        key_hash=hash_api_key(key),
    )
    with backend.sessions.begin() as session:
        session.add(api_key)
        session.flush()
        record(session, "api_key.created", ip, account.id, api_key)
        session.refresh(api_key)
    return NewApiKeyAnswer(**ApiKeyAnswer.model_validate(api_key).model_dump(), key=key)


@router.get("/api-keys", response_model=Page[ApiKeyAnswer])
def list_api_keys(account: LoggedInDep, backend: BackendDep, paging: PagingDep) -> Json:
    """List your API keys, including revoked ones."""
    with backend.sessions.begin() as session:
        return page(session, select(ApiKey).where(ApiKey.owner_id == account.id), ApiKey, paging)


@router.delete("/api-keys/{key_id}", status_code=204)
def revoke_api_key(key_id: UUID, account: LoggedInDep, backend: BackendDep, ip: IpDep) -> None:
    """Make a key useless from now on."""
    with backend.sessions.begin() as session:
        api_key = owned(session, ApiKey, key_id, account)
        if api_key.revoked_at is None:
            api_key.revoked_at = datetime.now(UTC)
            record(session, "api_key.revoked", ip, account.id, api_key)
