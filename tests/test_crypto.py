import numpy as np
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
from hypothesis import given
from hypothesis import strategies as st

from engine.crypto import (
    MIN_PASSWORD_LENGTH,
    SALT_SIZE,
    SlotPicker,
    check_password_strength,
    derive_keys,
)
from engine.errors import CapacityError, WeakPasswordError

SALT = bytes(range(16))
PASSWORD = "correct horse battery"

keys_strategy = st.binary(min_size=32, max_size=32)


def test_derive_keys_matches_an_independent_implementation() -> None:
    master = Argon2id(salt=SALT, length=32, iterations=3, lanes=4, memory_cost=64 * 1024).derive(
        PASSWORD.encode()
    )

    def expand(info: bytes) -> bytes:
        return HKDFExpand(hashes.SHA256(), 32, info).derive(master)

    keys = derive_keys(PASSWORD, SALT)

    assert keys.encryption == expand(b"steg/v1/encryption")
    assert keys.header_slots == expand(b"steg/v1/header-slots")
    assert keys.body_slots == expand(b"steg/v1/body-slots")


def test_salt_changes_every_key() -> None:
    first, second = derive_keys(PASSWORD, SALT), derive_keys(PASSWORD, bytes(16))

    assert first.encryption != second.encryption
    assert first.header_slots != second.header_slots
    assert first.body_slots != second.body_slots


def test_password_typed_with_combining_accents_gives_the_same_keys() -> None:
    assert derive_keys("caf\u00e9 caf\u00e9 caf\u00e9", SALT) == derive_keys(
        "cafe\u0301 cafe\u0301 cafe\u0301", SALT
    )


def test_keys_do_not_leak_through_repr() -> None:
    keys = derive_keys(PASSWORD, SALT)

    assert repr(keys.encryption) not in repr(keys)


def test_short_password_is_rejected() -> None:
    with pytest.raises(WeakPasswordError, match=str(MIN_PASSWORD_LENGTH)):
        check_password_strength("x" * (MIN_PASSWORD_LENGTH - 1))


def test_password_of_minimum_length_is_accepted() -> None:
    check_password_strength("x" * MIN_PASSWORD_LENGTH)


def naive_take(key: bytes, n_slots: int, used: set[int], count: int) -> list[int]:
    """Slow, obviously correct version of SlotPicker.take, one draw at a time."""
    encryptor = Cipher(algorithms.AES256(key), modes.CTR(bytes(16))).encryptor()
    free = n_slots - len(used)
    drawn: set[int] = set()
    target = min(count, free - count)
    limit = 2**64 - 2**64 % n_slots
    while len(drawn) < target:
        value = int.from_bytes(encryptor.update(bytes(8)), "little")
        if value < limit and value % n_slots not in used:
            drawn.add(value % n_slots)
    if target != count:
        drawn = set(range(n_slots)) - used - drawn
    return sorted(drawn)


@given(key=keys_strategy, n_slots=st.integers(1, 400), data=st.data())
def test_take_matches_the_naive_version(key: bytes, n_slots: int, data: st.DataObject) -> None:
    first_count = data.draw(st.integers(0, n_slots))
    second_count = data.draw(st.integers(0, n_slots - first_count))
    second_key = data.draw(keys_strategy)
    picker = SlotPicker(n_slots)

    first = picker.take(key, first_count).tolist()
    second = picker.take(second_key, second_count).tolist()

    assert first == naive_take(key, n_slots, set(), first_count)
    assert second == naive_take(second_key, n_slots, set(first), second_count)


def test_take_matches_the_naive_version_across_keystream_batches() -> None:
    key = b"k" * 32

    taken = SlotPicker(200_000).take(key, 90_000).tolist()

    assert taken == naive_take(key, 200_000, set(), 90_000)


@given(key=keys_strategy, n_slots=st.integers(1, 400), data=st.data())
def test_takes_are_distinct_and_never_overlap(
    key: bytes, n_slots: int, data: st.DataObject
) -> None:
    first_count = data.draw(st.integers(0, n_slots))
    picker = SlotPicker(n_slots)

    slots = np.concatenate([picker.take(key, first_count), picker.take(key, picker.free)])

    assert sorted(slots.tolist()) == list(range(n_slots))
    assert picker.free == 0


@pytest.mark.parametrize("count", [3, 7])
def test_every_slot_is_equally_likely(count: int) -> None:
    trials = 4000
    hits = np.zeros(10)
    for trial in range(trials):
        hits[SlotPicker(10).take(trial.to_bytes(32), count)] += 1

    expected = trials * count / 10
    assert np.all(np.abs(hits - expected) < 5 * np.sqrt(expected))


def test_taking_more_than_is_free_is_rejected() -> None:
    picker = SlotPicker(10)
    picker.take(bytes(32), 4)

    with pytest.raises(CapacityError):
        picker.take(bytes(32), 7)


def test_browsers_get_the_same_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """They need another library for it, and the messages have to stay readable everywhere."""
    here = derive_keys("correct horse battery", bytes(SALT_SIZE))

    monkeypatch.setattr("sys.platform", "emscripten")
    monkeypatch.delattr("engine.crypto.hash_secret_raw")

    assert derive_keys("correct horse battery", bytes(SALT_SIZE)) == here
