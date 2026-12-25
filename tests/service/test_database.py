from sqlalchemy import text

from service.backend import Backend
from service.db.connection import migrate


def test_an_older_version_can_run_on_a_newer_database(backend: Backend) -> None:
    """After a failed deployment, the version before it starts again. Its migrations are older."""
    with backend.engine.begin() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        connection.execute(text("UPDATE alembic_version SET version_num = 'from_the_future'"))
    try:
        migrate(backend.engine)
        with backend.engine.begin() as connection:
            now = connection.scalar(text("SELECT version_num FROM alembic_version"))
    finally:
        with backend.engine.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": version})

    assert now == "from_the_future"
