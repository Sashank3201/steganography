import base64
import traceback
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from service.keys import Keys
from service.settings import Settings

VALUES: dict[str, Any] = {
    "master_key": base64.b64encode(bytes(range(32))).decode(),
    "database_url": "postgresql+psycopg://steg:db-secret@db/steg",
    "redis_url": "redis://redis/0",
    "storage_url": "http://storage:8333",
    "storage_access_key": "steg",
    "storage_secret_key": "storage-secret",
}


def keys(**changes: Any) -> Keys:
    return Keys(Settings.model_validate(VALUES | changes))


@pytest.mark.parametrize("master_key", ["", "hunter2", "aHVudGVyMg==", "not/base64!"])
def test_a_bad_master_key_is_refused_without_repeating_it(master_key: str) -> None:
    with pytest.raises(ValidationError) as caught:
        Settings.model_validate(VALUES | {"master_key": master_key})

    printed = "".join(traceback.format_exception(caught.value))
    assert "32 random bytes" in printed
    assert not master_key or master_key not in printed


def test_settings_do_not_show_their_secrets() -> None:
    settings = Settings.model_validate(VALUES)

    for secret in ("db-secret", "storage-secret", VALUES["master_key"]):
        assert secret not in repr(settings) + str(settings)


def test_the_service_does_not_start_without_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in VALUES:
        monkeypatch.delenv(f"STEG_{name.upper()}", raising=False)

    with pytest.raises(ValidationError, match="master_key"):
        Settings()


@given(secret=st.binary(max_size=200), label=st.text(max_size=50))
def test_sealed_secrets_can_be_opened_again(secret: bytes, label: str) -> None:
    sealed = keys().seal(secret, label)

    assert keys().unseal(sealed, label) == secret
    assert keys().seal(secret, label) != sealed  # Every time is different.
    with pytest.raises(InvalidTag):
        keys().unseal(sealed, label + "x")
    with pytest.raises(InvalidTag):
        keys().unseal(sealed[:-1] + bytes([sealed[-1] ^ 1]), label)


def test_another_master_key_opens_nothing() -> None:
    other = keys(master_key=base64.b64encode(bytes(32)).decode())

    with pytest.raises(InvalidTag):
        other.unseal(keys().seal(b"secret", "label"), "label")
    assert other.tokens != keys().tokens
    assert other.fingerprint(b"x") != keys().fingerprint(b"x")


def test_fingerprints_tell_requests_apart() -> None:
    assert keys().fingerprint(b"ab", b"c") == keys().fingerprint(b"ab", b"c")
    assert keys().fingerprint(b"ab", b"c") != keys().fingerprint(b"a", b"bc")
