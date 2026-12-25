"""Keep track of stored files, so that none is left behind."""

import hashlib
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, update

from engine.pictures import describe
from service.backend import Backend
from service.db.models import File, User
from service.errors import ServiceError

MIME_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
CARRIERS = ("image/jpeg", "image/png")
"""What something can be hidden in. Leaks may also be WebP images."""
EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}

# Enough for the slowest upload. Afterwards, an unfinished one is cleaned up.
_UNFINISHED = timedelta(minutes=15)


def add(backend: Backend, owner_id: UUID, content: bytes, lifetime: timedelta | None) -> File:
    """Store an image for a limited time, or without a limit if the lifetime is None.

    The content comes from outside, so its type is taken from the content itself. Raises
    CarrierError if it is not an image and ServiceError if the account is full.
    """
    image = describe(content)
    now = datetime.now(UTC)
    file = File(
        id=uuid4(),
        owner_id=owner_id,
        storage_key=f"files/{uuid4()}",
        sha256=hashlib.sha256(content).hexdigest(),
        mime_type=MIME_TYPES[image.format],
        size_bytes=len(content),
        width=image.width,
        height=image.height,
        created_at=now,
        # The file is on record, and due for deletion, before it exists. Whatever goes wrong from
        # here on, no image is ever left in the storage without anybody knowing about it.
        expires_at=now + _UNFINISHED,
    )
    with backend.sessions.begin() as session:
        used = session.scalar(select(func.sum(File.size_bytes)).where(File.owner_id == owner_id))
        is_guest = session.scalar(select(User.expires_at.is_not(None)).where(User.id == owner_id))
        settings = backend.settings
        limit = settings.max_guest_bytes if is_guest else settings.max_account_bytes
        if (used or 0) + len(content) > limit:
            raise ServiceError(
                409, "storage_full", "Your storage is full. Delete some files first."
            )
        session.add(file)

    backend.storage.put(file.storage_key, content)

    file.expires_at = None if lifetime is None else now + lifetime
    with backend.sessions.begin() as session:
        session.execute(update(File).where(File.id == file.id).values(expires_at=file.expires_at))
    return file


def remove(backend: Backend, files: Iterable[File]) -> None:
    """Delete files for good. If this is interrupted, it can simply be repeated."""
    for file in files:
        backend.storage.delete(file.storage_key)
        with backend.sessions.begin() as session:
            session.execute(delete(File).where(File.id == file.id))
