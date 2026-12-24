"""The hidden payload: what gets written into a carrier, and how it is encrypted.

    salt (16) | magic (4) | version (1) | nonce (12) | body size (4) | ciphertext | GCM tag (16)
              |------------------- header -------------------------- |--------- body ---------|

The three parts are hidden separately because each one is needed to find the next: the salt
gives the keys, the keys locate the header, and the header says how long the body is.
See docs/payload-format.md.
"""

import os
import struct
from dataclasses import dataclass

import numpy as np
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from numpy.typing import NDArray

from engine.crypto import SALT_SIZE
from engine.errors import DamagedMessageError, NoMessageError, UnsupportedVersionError

MAGIC = b"STEG"
VERSION = 1
NONCE_SIZE = 12
TAG_SIZE = 16

_HEADER = struct.Struct(f">4sB{NONCE_SIZE}sI")
HEADER_SIZE = _HEADER.size
OVERHEAD = SALT_SIZE + HEADER_SIZE + TAG_SIZE

NO_MESSAGE = "No hidden message found. The password is wrong, or the image has no message."
DAMAGED = "A message was found, but the image was changed after it was hidden."


@dataclass(frozen=True)
class Header:
    nonce: bytes
    body_size: int


def bytes_to_bits(data: bytes) -> NDArray[np.uint8]:
    """Unpack bytes into an array of 0s and 1s, most significant bit first."""
    return np.unpackbits(np.frombuffer(data, dtype=np.uint8))


def bits_to_bytes(bits: NDArray[np.uint8]) -> bytes:
    """Undo bytes_to_bits."""
    return np.packbits(bits).tobytes()


def seal(message: bytes, key: bytes, salt: bytes) -> tuple[bytes, bytes]:
    """Encrypt a message and return its header and body."""
    nonce = os.urandom(NONCE_SIZE)
    header = _HEADER.pack(MAGIC, VERSION, nonce, len(message) + TAG_SIZE)
    # Authenticating the salt and header means no part of the payload can change unnoticed.
    return header, AESGCM(key).encrypt(nonce, message, salt + header)


def open_header(raw: bytes) -> Header:
    """Parse a header read from an image, which may be random noise."""
    magic, version, nonce, body_size = _HEADER.unpack(raw)
    if magic != MAGIC:
        raise NoMessageError(NO_MESSAGE)
    if version != VERSION:
        raise UnsupportedVersionError(
            f"The message uses payload format {version}, but this program only knows format "
            f"{VERSION}. It was hidden with a newer version, or the image was changed."
        )
    if body_size < TAG_SIZE:
        raise DamagedMessageError(DAMAGED)
    return Header(nonce, body_size)


def unseal(header: bytes, body: bytes, key: bytes, salt: bytes) -> bytes:
    """Decrypt a body, or raise DamagedMessageError if any part of the payload was altered."""
    nonce = open_header(header).nonce
    try:
        return AESGCM(key).decrypt(nonce, body, salt + header)
    except InvalidTag:
        raise DamagedMessageError(DAMAGED) from None
