"""Everything that the API and the workers share: settings, keys and connections."""

from dataclasses import dataclass
from typing import Self

from celery import Celery
from redis import Redis
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from service import queue
from service.db import connection
from service.keys import Keys
from service.settings import Settings
from service.storage import Storage
from service.vault import Vault


@dataclass(frozen=True)
class Backend:
    settings: Settings
    keys: Keys
    engine: Engine
    sessions: sessionmaker[Session]
    """Use sessions.begin() for a transaction that is saved at the end, unless something fails."""
    redis: Redis
    vault: Vault
    storage: Storage
    queue: Celery

    @classmethod
    def connect(cls, settings: Settings) -> Self:
        """Prepare all connections. They are opened when they are first needed."""
        keys = Keys(settings)
        engine = connection.connect(settings)
        redis = Redis.from_url(
            settings.redis_url.get_secret_value(), socket_timeout=5, socket_connect_timeout=5
        )
        return cls(
            settings=settings,
            keys=keys,
            engine=engine,
            sessions=sessionmaker(engine, expire_on_commit=False),
            redis=redis,
            vault=Vault(redis, keys),
            storage=Storage(settings),
            queue=queue.connect(settings),
        )

    def close(self) -> None:
        self.engine.dispose()
        self.redis.close()
        self.queue.close()
