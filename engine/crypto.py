"""Password-derived keys, and the key-seeded choice of where to hide each bit.

Every primitive comes from an audited library. This module only wires them together.
"""

import sys
import unicodedata
from dataclasses import dataclass, field

import numpy as np
from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
from numpy.typing import NDArray

from engine.errors import CapacityError, WeakPasswordError

KEY_SIZE = 32
SALT_SIZE = 16
MARK_ID_SIZE = 8  # A recipient's mark is a random number of 64 bits.
MIN_PASSWORD_LENGTH = 12

# RFC 9106's recommended settings for machines that cannot spare 2 GiB per guess.
# Changing any of these makes existing messages unreadable.
ARGON2_ITERATIONS = 3
ARGON2_MEMORY_KIB = 64 * 1024
ARGON2_LANES = 4

# Batch size only affects speed and memory, never which slots are chosen.
_MIN_BATCH = 256
_MAX_BATCH = 1 << 20


@dataclass(frozen=True)
class MessageKeys:
    """Independent keys for one message. Knowing one reveals nothing about the others."""

    encryption: bytes = field(repr=False)
    header_slots: bytes = field(repr=False)
    body_slots: bytes = field(repr=False)


def _normalize(password: str) -> str:
    # The same accented letter can be typed as one code point or two, depending on the OS.
    return unicodedata.normalize("NFC", password)


def check_password_strength(password: str) -> None:
    """Raise WeakPasswordError if the password is too short to resist offline guessing."""
    if len(_normalize(password)) < MIN_PASSWORD_LENGTH:
        raise WeakPasswordError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")


def _stretch(password: bytes, salt: bytes) -> bytes:
    if sys.platform == "emscripten":
        # Browsers have no threads, and argon2-cffi cannot do without. This one computes the lanes
        # one after the other, with the same result.
        slow = Argon2id(
            salt=salt,
            length=KEY_SIZE,
            iterations=ARGON2_ITERATIONS,
            lanes=ARGON2_LANES,
            memory_cost=ARGON2_MEMORY_KIB,
        )
        return slow.derive(password)
    return hash_secret_raw(
        secret=password,
        salt=salt,
        time_cost=ARGON2_ITERATIONS,
        memory_cost=ARGON2_MEMORY_KIB,
        parallelism=ARGON2_LANES,
        hash_len=KEY_SIZE,
        type=Type.ID,
    )


def derive_keys(password: str, salt: bytes) -> MessageKeys:
    """Stretch the password with Argon2id, then split the result into one key per purpose."""
    master = _stretch(_normalize(password).encode(), salt)

    def expand(purpose: str) -> bytes:
        return HKDFExpand(hashes.SHA256(), KEY_SIZE, f"steg/v1/{purpose}".encode()).derive(master)

    return MessageKeys(
        encryption=expand("encryption"),
        header_slots=expand("header-slots"),
        body_slots=expand("body-slots"),
    )


def random_signs(key: bytes, mark_id: int, count: int) -> NDArray[np.int8]:
    """Return one recipient's sequence of +1 and -1.

    Without the key it looks like coin tosses, and it says nothing about anybody else's sequence.
    """
    own_key = HKDFExpand(
        hashes.SHA256(), KEY_SIZE, b"steg/v1/mark" + mark_id.to_bytes(MARK_ID_SIZE)
    ).derive(key)
    # A source of random numbers, not encryption, so there is nothing to authenticate.
    # nosemgrep: crypto-mode-without-authentication
    keystream = Cipher(algorithms.AES256(own_key), modes.CTR(bytes(16))).encryptor()
    coins = np.frombuffer(keystream.update(bytes(count // 8 + 1)), dtype=np.uint8)
    return 2 * np.unpackbits(coins, count=count).astype(np.int8) - 1


class SlotPicker:
    """Hands out places to hide bits, never the same one twice.

    A slot is a number from 0 to n_slots - 1; the carrier decides what it refers to. The choice
    is driven by an AES-CTR keystream instead of NumPy's generators because it must be
    unpredictable without the key, and NumPy may change its random streams between versions.
    """

    def __init__(self, n_slots: int) -> None:
        self._n_slots = n_slots
        self._used = np.zeros(n_slots, dtype=np.bool_)

    @property
    def free(self) -> int:
        """How many slots are still available."""
        return self._n_slots - int(np.count_nonzero(self._used))

    def take(self, key: bytes, count: int) -> NDArray[np.int64]:
        """Pick `count` unused slots uniformly at random, in ascending order.

        Each key must be used for one take only.
        """
        free = self.free
        if count > free:
            raise CapacityError(f"Needs {count} slots but only {free} are free.")

        # Random draws rarely hit a free slot once most are gone, so when more than half are
        # wanted, draw the ones to leave out instead.
        left_out = free - count
        drawn = self._draw(key, min(count, left_out))
        chosen = drawn if count <= left_out else ~(self._used | drawn)

        self._used |= chosen
        return np.flatnonzero(chosen).astype(np.int64)

    def _draw(self, key: bytes, count: int) -> NDArray[np.bool_]:
        """Mark `count` distinct unused slots, taking keystream values in order."""
        # Again a source of random numbers.
        # nosemgrep: crypto-mode-without-authentication
        keystream = Cipher(algorithms.AES256(key), modes.CTR(bytes(16))).encryptor()
        # Values above the last full multiple of n_slots would favour low-numbered slots.
        highest_fair_value = np.uint64(2**64 - 2**64 % self._n_slots - 1)
        unavailable = self._used.copy()

        while count > 0:
            batch = min(max(2 * count, _MIN_BATCH), _MAX_BATCH)
            values = np.frombuffer(keystream.update(bytes(8 * batch)), dtype="<u8")
            slots = (values[values <= highest_fair_value] % self._n_slots).astype(np.int64)
            slots = slots[~unavailable[slots]]
            _, first_seen = np.unique(slots, return_index=True)
            new = slots[np.sort(first_seen)][:count]
            unavailable[new] = True
            count -= len(new)

        return unavailable & ~self._used
