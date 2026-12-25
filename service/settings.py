"""Settings, read from environment variables that start with STEG_.

Secrets have no defaults on purpose: the service refuses to start without them.
"""

import base64
import binascii
from datetime import timedelta

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MASTER_KEY_SIZE = 32


class Settings(BaseSettings):
    # Without hide_input_in_errors, a mistyped secret would show up in the logs.
    model_config = SettingsConfigDict(env_prefix="STEG_", frozen=True, hide_input_in_errors=True)

    master_key: SecretStr
    """32 random bytes as Base64. All other keys come from it. Losing it means losing campaigns."""

    database_url: SecretStr
    redis_url: SecretStr
    storage_url: str
    storage_access_key: str
    storage_secret_key: SecretStr
    storage_bucket: str = "steg"

    max_upload_bytes: int = 25_000_000
    max_arriving_bytes: int = 75_000_000
    """How much each process of the API receives at the same time."""
    max_account_bytes: int = 2_000_000_000
    """How much one account may store at the same time."""
    max_guest_bytes: int = 100_000_000
    max_bytes_of_all_guests: int = 5_000_000_000
    attempts_per_minute: int = 10
    """How many accounts one address may create or log in to within a minute."""
    max_active_jobs: int = 20
    """How many unfinished jobs one account may have."""
    max_guest_jobs: int = 5

    file_lifetime: timedelta = timedelta(hours=24)
    copy_lifetime: timedelta = timedelta(days=7)
    """How long marked copies can be downloaded. Tracing keeps working afterwards."""
    message_lifetime: timedelta = timedelta(minutes=15)
    """How long an extracted message can be picked up."""
    token_lifetime: timedelta = timedelta(minutes=30)
    guest_lifetime: timedelta = timedelta(days=1)
    """When a guest's account is deleted, together with everything in it."""

    @field_validator("master_key")
    @classmethod
    def _is_a_key(cls, value: SecretStr) -> SecretStr:
        try:
            size = len(base64.b64decode(value.get_secret_value(), validate=True))
        except binascii.Error:
            size = 0
        if size != MASTER_KEY_SIZE:
            raise ValueError(f"must be {MASTER_KEY_SIZE} random bytes, encoded as Base64")
        return value
