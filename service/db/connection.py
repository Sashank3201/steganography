"""Connect to PostgreSQL and bring its tables up to date."""

import logging

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine

from service.settings import Settings

_log = logging.getLogger(__name__)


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
    """Apply all migrations that this database has not seen yet.

    If a new version fails, the one before it starts again, on a database that is already newer.
    So every migration has to leave the version before it working, and that one has nothing to do.
    """
    config = Config()
    config.set_main_option("script_location", "service.db:migrations")
    known = {script.revision for script in ScriptDirectory.from_config(config).walk_revisions()}
    with engine.begin() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
        if current is not None and current not in known:
            _log.warning("The database is newer than this version. That is normal after a rollback")
            return
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
