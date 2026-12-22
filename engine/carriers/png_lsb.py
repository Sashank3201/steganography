"""Hide messages in the last bit of a PNG's colour values.

This is the learning baseline: high capacity and invisible to the eye, but one JPEG save
destroys the message, and simple statistics can tell that something is there.
"""

import io
import os
import warnings
from typing import Any, Self

import numpy as np
from numpy.typing import NDArray
from PIL import Image, UnidentifiedImageError

from engine.crypto import KEY_SIZE, SALT_SIZE, SlotPicker, check_password_strength, derive_keys
from engine.errors import CapacityError, CarrierError, DamagedMessageError, NoMessageError
from engine.payload import (
    DAMAGED,
    HEADER_SIZE,
    NO_MESSAGE,
    OVERHEAD,
    bits_to_bytes,
    bytes_to_bits,
    open_header,
    seal,
    unseal,
)

MAX_PIXELS = 50_000_000

# The salt has to be found before any key exists, so its slots are public by design. The salt
# is random and reveals nothing; scattering it avoids a patch of noise in one corner.
_SALT_SLOTS_KEY = bytes(KEY_SIZE)

_BIT_DEPTH_OFFSET = 24  # Signature (8), IHDR length and name (8), width and height (8).
_KEPT_METADATA = ("icc_profile", "dpi", "exif")


class PngCarrier:
    """A decoded PNG whose colour values each offer one slot. Transparency is never touched."""

    def __init__(self, pixels: NDArray[np.uint8], metadata: dict[str, Any]) -> None:
        self._channels: int = pixels.shape[2]
        self._colours = 1 if self._channels <= 2 else 3
        self._values = pixels.reshape(-1).copy()
        self._shape = pixels.shape
        self._metadata = metadata
        self.n_slots: int = pixels.shape[0] * pixels.shape[1] * self._colours

    @classmethod
    def from_bytes(cls, data: bytes) -> Self:
        """Decode a PNG from an untrusted source, or raise CarrierError."""
        with warnings.catch_warnings():
            # Pillow warns about odd files; anything that matters is raised as an error below.
            warnings.simplefilter("ignore")
            try:
                with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
                    _check_supported(image, data)
                    image.load()
                    pixels = np.asarray(_with_plain_channels(image))
                    metadata = {k: image.info[k] for k in _KEPT_METADATA if k in image.info}
            except CarrierError:
                raise
            except UnidentifiedImageError:
                raise CarrierError("This file is not a PNG image.") from None
            except Image.DecompressionBombError:
                raise CarrierError(_too_large()) from None
            except Exception as error:
                # Malformed files make Pillow raise almost anything, even AssertionError.
                raise CarrierError("This PNG is damaged and cannot be read.") from error
        return cls(np.atleast_3d(pixels), metadata)

    def to_bytes(self) -> bytes:
        """Encode as PNG, which is lossless, so every hidden bit survives."""
        pixels = self._values.reshape(self._shape)
        image = Image.fromarray(pixels[:, :, 0] if self._channels == 1 else pixels)
        buffer = io.BytesIO()
        image.save(buffer, "PNG", **self._metadata)
        return buffer.getvalue()

    def read(self, slots: NDArray[np.int64]) -> NDArray[np.uint8]:
        """Return the bit stored in each slot."""
        return np.bitwise_and(self._values[self._offsets(slots)], np.uint8(1))

    def write(self, slots: NDArray[np.int64], bits: NDArray[np.uint8]) -> None:
        """Store one bit in each slot."""
        offsets = self._offsets(slots)
        self._values[offsets] = (self._values[offsets] & 0xFE) | bits

    def _offsets(self, slots: NDArray[np.int64]) -> NDArray[np.int64]:
        return slots // self._colours * self._channels + slots % self._colours


def _too_large() -> str:
    return f"This image is too large. The limit is {MAX_PIXELS:,} pixels."


def _check_supported(image: Image.Image, data: bytes) -> None:
    """Refuse files that would exhaust memory or silently lose content, before decoding."""
    if image.width * image.height > MAX_PIXELS:
        raise CarrierError(_too_large())
    if getattr(image, "is_animated", False):
        raise CarrierError("Animated PNGs are not supported.")
    if data[_BIT_DEPTH_OFFSET] == 16:
        raise CarrierError("16-bit PNGs are not supported. Convert the image to 8-bit first.")


def _with_plain_channels(image: Image.Image) -> Image.Image:
    """Convert palette, 1-bit and colour-key images, whose last bits would be visible."""
    if image.mode in ("LA", "RGBA"):
        return image
    if image.has_transparency_data:
        return image.convert("RGBA")
    if image.mode == "1":
        return image.convert("L")
    if image.mode == "P":
        return image.convert("RGB")
    return image


def _capacity(carrier: PngCarrier) -> int:
    return carrier.n_slots // 8 - OVERHEAD


def capacity(image: bytes) -> int:
    """Return the longest message, in bytes, that fits in a PNG."""
    return max(0, _capacity(PngCarrier.from_bytes(image)))


def embed(cover: bytes, message: bytes, password: str) -> bytes:
    """Hide an encrypted message in a PNG and return the new PNG."""
    check_password_strength(password)
    carrier = PngCarrier.from_bytes(cover)
    limit = _capacity(carrier)
    if limit < 0:
        raise CapacityError("This image is too small to hold any message.")
    if len(message) > limit:
        raise CapacityError(
            f"The message is {len(message)} bytes but this image holds at most {limit} bytes."
        )

    salt = os.urandom(SALT_SIZE)
    keys = derive_keys(password, salt)
    header, body = seal(message, keys.encryption, salt)

    picker = SlotPicker(carrier.n_slots)
    for key, part in (
        (_SALT_SLOTS_KEY, salt),
        (keys.header_slots, header),
        (keys.body_slots, body),
    ):
        bits = bytes_to_bits(part)
        carrier.write(picker.take(key, len(bits)), bits)
    return carrier.to_bytes()


def extract(stego: bytes, password: str) -> bytes:
    """Recover the message that embed() hid in a PNG."""
    carrier = PngCarrier.from_bytes(stego)
    if _capacity(carrier) < 0:
        raise NoMessageError(NO_MESSAGE)
    picker = SlotPicker(carrier.n_slots)

    def read(key: bytes, size: int) -> bytes:
        return bits_to_bytes(carrier.read(picker.take(key, 8 * size)))

    salt = read(_SALT_SLOTS_KEY, SALT_SIZE)
    keys = derive_keys(password, salt)
    header = read(keys.header_slots, HEADER_SIZE)
    body_size = open_header(header).body_size
    if 8 * body_size > picker.free:
        raise DamagedMessageError(DAMAGED)
    return unseal(header, read(keys.body_slots, body_size), keys.encryption, salt)
