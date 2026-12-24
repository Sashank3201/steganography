import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from hypothesis import given
from hypothesis import strategies as st

from engine.crypto import SALT_SIZE
from engine.errors import DamagedMessageError, NoMessageError, UnsupportedVersionError
from engine.payload import (
    HEADER_SIZE,
    OVERHEAD,
    bits_to_bytes,
    bytes_to_bits,
    open_header,
    seal,
    unseal,
)

KEY = b"k" * 32
SALT = b"s" * 16


def flip_bit(data: bytes, bit: int) -> bytes:
    changed = bytearray(data)
    changed[bit // 8] ^= 1 << (bit % 8)
    return bytes(changed)


def test_bits_are_most_significant_first() -> None:
    assert bytes_to_bits(b"\x80\x03").tolist() == [1] + [0] * 7 + [0] * 6 + [1, 1]


@given(st.binary())
def test_bits_round_trip(data: bytes) -> None:
    assert bits_to_bytes(bytes_to_bits(data)) == data


@given(st.binary())
def test_unseal_returns_the_sealed_message(message: bytes) -> None:
    header, body = seal(message, KEY, SALT)

    assert unseal(header, body, KEY, SALT) == message


def test_layout_matches_the_documented_format() -> None:
    header, body = seal(b"attack at dawn", KEY, SALT)

    assert header[:4] == b"STEG"
    assert header[4] == 1
    nonce, body_size = header[5:17], int.from_bytes(header[17:21], "big")
    assert len(header) == HEADER_SIZE == 21
    assert body_size == len(body) == len(b"attack at dawn") + 16
    assert AESGCM(KEY).decrypt(nonce, body, SALT + header) == b"attack at dawn"


def test_overhead_is_everything_but_the_message() -> None:
    header, body = seal(b"12345", KEY, SALT)

    assert SALT_SIZE + len(header) + len(body) - 5 == OVERHEAD


def test_header_announces_the_body_size() -> None:
    header, body = seal(b"message", KEY, SALT)

    assert open_header(header).body_size == len(body)


def test_same_message_never_seals_the_same_way_twice() -> None:
    first, second = seal(b"message", KEY, SALT), seal(b"message", KEY, SALT)

    assert first[0] != second[0]
    assert first[1] != second[1]


def test_header_without_the_magic_means_no_message() -> None:
    with pytest.raises(NoMessageError):
        open_header(bytes(HEADER_SIZE))


def test_unknown_version_is_reported() -> None:
    header, _ = seal(b"message", KEY, SALT)

    # A damaged version number looks the same as a future one, so the message has to name both.
    with pytest.raises(UnsupportedVersionError, match=r"format 99.*newer version.*was changed"):
        open_header(header[:4] + bytes([99]) + header[5:])


@given(st.binary(min_size=HEADER_SIZE, max_size=HEADER_SIZE))
def test_garbage_headers_never_crash(raw: bytes) -> None:
    with pytest.raises((NoMessageError, UnsupportedVersionError)):
        open_header(raw)


def test_body_smaller_than_the_tag_is_damaged() -> None:
    header, _ = seal(b"message", KEY, SALT)

    with pytest.raises(DamagedMessageError):
        open_header(header[:17] + (15).to_bytes(4, "big"))


@given(data=st.data())
def test_any_flipped_bit_is_detected(data: st.DataObject) -> None:
    header, body = seal(b"message", KEY, SALT)
    sealed = SALT + header + body
    changed = flip_bit(sealed, data.draw(st.integers(0, len(sealed) * 8 - 1)))
    salt, rest = changed[:SALT_SIZE], changed[SALT_SIZE:]

    with pytest.raises((NoMessageError, UnsupportedVersionError, DamagedMessageError)):
        unseal(rest[:HEADER_SIZE], rest[HEADER_SIZE:], KEY, salt)


def test_wrong_key_is_rejected() -> None:
    header, body = seal(b"message", KEY, SALT)

    with pytest.raises(DamagedMessageError):
        unseal(header, body, b"x" * 32, SALT)
