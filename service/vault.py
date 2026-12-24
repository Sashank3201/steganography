"""Hand passwords and messages from the API to the workers and back, without storing them.

They are encrypted, exist only in the memory of Redis, and vanish after a short time. So neither
the database nor its backups ever contain them.
"""

import json
from collections.abc import Mapping
from datetime import timedelta
from uuid import UUID

from redis import Redis

from service.keys import Keys


class Vault:
    def __init__(self, redis: "Redis", keys: Keys) -> None:
        self._redis = redis
        self._keys = keys

    def put(self, job_id: UUID, secrets: Mapping[str, str], lifetime: timedelta) -> None:
        name = _name(job_id)
        self._redis.set(name, self._keys.seal(json.dumps(secrets).encode(), name), ex=lifetime)

    def take(self, job_id: UUID) -> dict[str, str] | None:
        """Return the secrets of a job and forget them, or None if they are gone."""
        return self._open(job_id, self._redis.getdel(_name(job_id)))

    def look(self, job_id: UUID) -> dict[str, str] | None:
        """Return the secrets of a job but keep them until they expire."""
        return self._open(job_id, self._redis.get(_name(job_id)))

    def _open(self, job_id: UUID, sealed: object) -> dict[str, str] | None:
        if not isinstance(sealed, bytes):
            return None
        secrets: dict[str, str] = json.loads(self._keys.unseal(sealed, _name(job_id)))
        return secrets


def _name(job_id: UUID) -> str:
    return f"vault:{job_id}"
