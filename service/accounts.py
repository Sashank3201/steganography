"""What has to happen when somebody leaves."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, select, update

from service import files
from service.backend import Backend
from service.db.models import Campaign, File, User


def remove(backend: Backend, user_id: UUID) -> None:
    """Delete an account and everything that belongs to it.

    If this is interrupted, the account has already expired. Upkeep then deletes the rest.
    """
    with backend.sessions.begin() as session:
        session.execute(update(User).where(User.id == user_id).values(expires_at=datetime.now(UTC)))
        session.execute(delete(Campaign).where(Campaign.owner_id == user_id))
        belongings = session.scalars(select(File).where(File.owner_id == user_id)).all()
    files.remove(backend, belongings)
    with backend.sessions.begin() as session:
        session.execute(delete(User).where(User.id == user_id))  # The database deletes the rest.
