"""How Alembic reaches the database.

To add a migration after changing models.py, with STEG_ variables set:
uv run --extra service alembic revision --autogenerate -m "what changed"
"""

from alembic import context
from sqlalchemy import Connection

from service.db.connection import connect
from service.db.models import Base
from service.settings import Settings


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


given: Connection | None = context.config.attributes.get("connection")
if given is not None:
    run(given)
else:
    with connect(Settings()).begin() as own:
        run(own)
