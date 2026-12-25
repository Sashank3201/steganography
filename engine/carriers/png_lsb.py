"""Hide messages in the last bit of a PNG's colour values.

This is the learning baseline: high capacity and invisible to the eye, but one JPEG save
destroys the message, and simple statistics can tell that something is there.
"""

import io
import warnings
from typing import Any, Self

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from engine.carriers.base import TOO_LARGE, Carrier, check_size
from engine.errors import CarrierError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_BIT_DEPTH_OFFSET = 24  # Signature (8), IHDR length and name (8), width and height (8).
_KEPT_METADATA = ("icc_profile", "dpi", "exif")


class PngCarrier(Carrier):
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
        image = open_png(data)
        metadata = {k: image.info[k] for k in _KEPT_METADATA if k in image.info}
        return cls(np.atleast_3d(np.asarray(image)), metadata)

    @property
    def pixels(self) -> NDArray[np.uint8]:
        """The colour values as height x width x colours, without transparency."""
        return self._values.reshape(self._shape)[:, :, : self._colours]

    def to_bytes(self, compression: int = 6) -> bytes:
        """Encode as PNG, which is lossless, so every hidden bit survives.

        Most programs use 6, so files with a hidden message should not stand out by using another
        one. But 3 is several times faster and hardly makes the files larger.
        """
        pixels = self._values.reshape(self._shape)
        image = Image.fromarray(pixels[:, :, 0] if self._channels == 1 else pixels)
        buffer = io.BytesIO()
        image.save(buffer, "PNG", compress_level=compression, **self._metadata)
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


def open_png(data: bytes) -> Image.Image:
    """Decode a PNG from an untrusted source, or raise CarrierError.

    The result has one or three colours, and perhaps transparency, with 8 bits each.
    """
    with warnings.catch_warnings():
        # Pillow warns about odd files; anything that matters is raised as an error below.
        warnings.simplefilter("ignore")
        try:
            with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
                _check_supported(image, data)
                image.load()
                return _with_plain_channels(image)
        except CarrierError:
            raise
        except Image.DecompressionBombError:
            raise CarrierError(TOO_LARGE) from None
        except Exception as error:
            # Malformed files make Pillow raise almost anything, even AssertionError.
            raise CarrierError("This PNG is damaged and cannot be read.") from error


def _check_supported(image: Image.Image, data: bytes) -> None:
    """Refuse files that would exhaust memory or silently lose content, before decoding."""
    check_size(image.width, image.height)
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
