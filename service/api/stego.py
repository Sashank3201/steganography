"""Hide messages, get them back, and look for traces of hidden data."""

import base64
import binascii

from fastapi import APIRouter
from pydantic import SecretStr

from engine.crypto import check_password_strength
from engine.errors import WeakPasswordError
from service.api import jobs
from service.api.common import ERRORS, Account, AccountDep, BackendDep, IpDep, owned
from service.api.once import Attempt, AttemptDep
from service.api.schemas import EmbedRequest, ExtractRequest, FileRequest, JobAnswer
from service.backend import Backend
from service.db.models import File, Job, JobType
from service.errors import ServiceError, from_engine
from service.files import CARRIERS

router = APIRouter(prefix="/v1", tags=["Steganography"], responses=ERRORS)


@router.post("/stego/capacity", status_code=202)
def measure_capacity(
    body: FileRequest, account: AccountDep, backend: BackendDep, ip: IpDep, attempt: AttemptDep
) -> JobAnswer:
    """Find out how many bytes an image can hide. The result has one number for each mode."""
    return _start(JobType.CAPACITY, body, account, backend, ip, attempt)


@router.post("/stego/embed", status_code=202)
def embed_message(
    body: EmbedRequest, account: AccountDep, backend: BackendDep, ip: IpDep, attempt: AttemptDep
) -> JobAnswer:
    """Hide an encrypted message in an image. The result is the ID of a new file.

    The password is never stored. Without it, nobody can read the message, and that includes us.
    """
    password = body.password.get_secret_value()
    try:
        check_password_strength(password)
    except WeakPasswordError as error:
        raise from_engine(error) from None
    secrets = {"password": password, "message_base64": _encoded(body)}
    options = {"mode": body.mode.value}
    return _start(JobType.EMBED, body, account, backend, ip, attempt, options, secrets)


@router.post("/stego/extract", status_code=202)
def extract_message(
    body: ExtractRequest, account: AccountDep, backend: BackendDep, ip: IpDep, attempt: AttemptDep
) -> JobAnswer:
    """Get a hidden message back. Pick it up within 15 minutes; then it is forgotten."""
    secrets = {"password": body.password.get_secret_value()}
    return _start(JobType.EXTRACT, body, account, backend, ip, attempt, None, secrets)


@router.post("/analyze", status_code=202)
def analyze_image(
    body: FileRequest, account: AccountDep, backend: BackendDep, ip: IpDep, attempt: AttemptDep
) -> JobAnswer:
    """Look for traces of hidden data, without a password."""
    return _start(JobType.ANALYZE, body, account, backend, ip, attempt)


def _start(
    kind: JobType,
    body: FileRequest,
    account: Account,
    backend: Backend,
    ip: str,
    attempt: Attempt | None,
    options: dict[str, str] | None = None,
    secrets: dict[str, str] | None = None,
) -> JobAnswer:
    with backend.sessions.begin() as session:
        file = owned(session, File, body.file_id, account)
    if file.mime_type not in CARRIERS:
        raise ServiceError(422, "unsuitable_image", "Only JPEG and PNG images can be used here.")
    job = Job(owner_id=account.id, type=kind, input_file_id=file.id, options=options or {})
    return jobs.start(backend, account, ip, attempt, job, secrets)


def _encoded(body: EmbedRequest) -> str:
    """Return the message as Base64, however it was sent."""
    if body.message is not None:
        return base64.b64encode(body.message.get_secret_value().encode()).decode()
    encoded = (body.message_base64 or SecretStr("")).get_secret_value()
    try:
        base64.b64decode(encoded, validate=True)
    except binascii.Error:
        raise ServiceError(422, "invalid_request", "message_base64 is not valid Base64.") from None
    return encoded
