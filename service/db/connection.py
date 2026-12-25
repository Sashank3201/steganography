"""Connect to PostgreSQL and bring its tables up to date."""

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine

from service.settings import Settings


def connect(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url.get_secret_value(),
        hide_parameters=True,  # Otherwise, errors would quote the values that somebody sent.
        pool_pre_ping=True,  # Notice connections that died, for example after a restart.
        pool_size=10,
        max_overflow=30,  # The API answers up to 40 requests at the same time.
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=20000"},
    )


def migrate(engine: Engine, revision: str = "head") -> None:
    """Apply all migrations that this database has not seen yet."""
    config = Config()
    config.set_main_option("script_location", "service.db:migrations")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
