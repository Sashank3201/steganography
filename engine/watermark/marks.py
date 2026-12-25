"""Give every recipient a copy of a picture with an invisible mark of their own.

A mark is a faint pattern in the brightness. In every block of 8x8 pixels, eight low frequencies
become a little stronger or a little weaker, and random signs decide which. Every recipient has
other signs, so whoever has the original and the key can tell the copies apart.

Changing anything here makes the copies of existing campaigns untraceable.
"""

from functools import cached_property
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from engine.carriers.jpeg_dct import WAVES
from engine.carriers.jpeg_file import MAX_COEFFICIENT, JpegImage
from engine.carriers.png_lsb import PNG_SIGNATURE, PngCarrier
from engine.crypto import random_signs
from engine.pictures import brightness
from engine.watermark.features import Features, find_features

# The lowest frequencies are the last ones that shrinking and recompression destroy. The weights
# say how much a change in each one stands out: the steps of standard JPEG tables at quality 50.
_ROWS, _COLUMNS = np.array([(0, 1), (1, 0), (0, 2), (1, 1), (2, 0), (1, 2), (2, 1), (3, 0)]).T
_WEIGHTS = np.array([11, 12, 10, 12, 14, 14, 13, 14], dtype=np.float32)
FREQUENCIES = len(_WEIGHTS)

# One row for each frequency: what it looks like in the 64 pixels of a block.
_PATTERNS = np.array(
    [np.outer(WAVES[row], WAVES[column]) for row, column in zip(_ROWS, _COLUMNS, strict=True)],
    dtype=np.float32,
).reshape(FREQUENCIES, 64)

# The mark is as strong as possible while the average change stays at 46 dB, but no stronger than
# the limit. Otherwise, a mostly empty picture would get all of it in its few busy places.
_MEAN_SQUARE_CHANGE = 255**2 / 10**4.6
_LARGEST_STRENGTH = 0.7
_TYPICAL_TEXTURE = 6.0
_LEAST_TEXTURE = 0.5
_MOST_TEXTURE = 48.0

_ROOM = 4  # How far from black and white a pixel has to be to become darker and brighter.


class _Canvas(Protocol):
    """An image file whose frequencies can be changed."""

    steps: NDArray[np.float64]
    """The smallest possible change of each frequency."""

    def paint(self, changes: NDArray[np.float32]) -> bytes:
        """Return the image file with these changes. Every call starts from the original."""


class _JpegCanvas:
    """Changes the numbers stored in the file, so nothing is ever recompressed."""

    def __init__(self, data: bytes) -> None:
        self._image = JpegImage.from_bytes(data)
        rows, columns = self._image.height // 8, self._image.width // 8
        self._values = self._image.components[0][:rows, :columns]
        self._before = self._values[:, :, _ROWS, _COLUMNS]
        self.steps = self._image.luma_steps[_ROWS, _COLUMNS].astype(np.float64)

    def paint(self, changes: NDArray[np.float32]) -> bytes:
        after = self._before + np.round(changes / self.steps)
        self._values[:, :, _ROWS, _COLUMNS] = np.clip(after, -MAX_COEFFICIENT, MAX_COEFFICIENT)
        return self._image.to_bytes()


class _PngCanvas:
    """Changes all colours of a pixel by the same amount, so that only the brightness changes."""

    steps = np.full(FREQUENCIES, 0.01)  # Pixels can show a pattern of nearly any strength.

    def __init__(self, data: bytes) -> None:
        self._image = PngCarrier.from_bytes(data)
        self._before = self._image.pixels.copy()

    def paint(self, changes: NDArray[np.float32]) -> bytes:
        pattern = np.round(pixels_of(changes)).astype(np.int16)
        rows, columns = pattern.shape
        after = self._before[:rows, :columns] + pattern[:, :, None]
        self._image.pixels[:rows, :columns] = np.clip(after, 0, 255, out=after)
        return self._image.to_bytes(compression=3)


class Original:
    """The picture that all copies are made from. It is also needed to trace a leak."""

    def __init__(self, data: bytes) -> None:
        """Decode a JPEG or PNG from an untrusted source, or raise CarrierError."""
        self.data = data
        is_png = data.startswith(PNG_SIGNATURE)
        self._canvas: _Canvas = _PngCanvas(data) if is_png else _JpegCanvas(data)
        self.brightness = brightness(data)
        self.frequencies = frequencies_of(self.brightness)
        self.strength = _strength(self.brightness, self._canvas.steps)
        """How much a mark changes each frequency of each block."""

        # Nothing is brighter than white or darker than black, so half of a pattern is lost there.
        full = _tiles(np.abs(self.brightness - 127.5), 8) > 127.5 - _ROOM
        self.expected = (
            self.strength * (1 - full.mean(axis=(2, 3), dtype=np.float32) / 2)[..., None]
        )
        """How much of that change an untouched copy shows."""

    @cached_property
    def features(self) -> Features:
        """What helps to lay a leak over the original. Takes a moment, so only when needed."""
        return find_features(self.brightness)

    def copy(self, key: bytes, mark_id: int) -> bytes:
        """Return the copy for one recipient, in the same format as the original."""
        return self._canvas.paint(self.strength * self.signs(key, mark_id))

    def signs(self, key: bytes, mark_id: int) -> NDArray[np.int8]:
        """Return in which direction a recipient's mark changes each frequency of each block."""
        return random_signs(key, mark_id, self.strength.size).reshape(self.strength.shape)


def frequencies_of(picture: NDArray[np.float32]) -> NDArray[np.float32]:
    """Return how strong each of the marked frequencies is in each complete block."""
    blocks = _tiles(picture, 8)
    values: NDArray[np.float32] = blocks.reshape(*blocks.shape[:2], 64) @ _PATTERNS.T
    return values


def pixels_of(frequencies: NDArray[np.float32]) -> NDArray[np.float32]:
    """Draw the picture that has only these frequencies."""
    rows, columns = frequencies.shape[:2]
    blocks: NDArray[np.float32] = (frequencies @ _PATTERNS).reshape(rows, columns, 8, 8)
    return blocks.transpose(0, 2, 1, 3).reshape(8 * rows, 8 * columns)


def _tiles(picture: NDArray[np.float32], size: int) -> NDArray[np.float32]:
    """Cut a picture into square tiles: tile row, tile column, then the pixels."""
    rows, columns = picture.shape[0] // size, picture.shape[1] // size
    complete = picture[: rows * size, : columns * size]
    return complete.reshape(rows, size, columns, size).transpose(0, 2, 1, 3)


def _strength(picture: NDArray[np.float32], steps: NDArray[np.float64]) -> NDArray[np.float32]:
    """Decide how much each frequency of each block can change without being noticed.

    Changes hide in leaves or gravel, but not in a clear sky. The calmest quarter of a block
    decides, because around a roof below that sky, every change would show in the sky.
    """
    rows, columns = picture.shape[0] // 8, picture.shape[1] // 8
    quarters = _tiles(picture[: 8 * rows, : 8 * columns], 4).std(axis=(2, 3))
    texture = quarters.reshape(rows, 2, columns, 2).min(axis=(1, 3))
    hidden = (np.minimum(texture, _MOST_TEXTURE) / _TYPICAL_TEXTURE) ** 0.7
    hidden[texture < _LEAST_TEXTURE] = 0
    unnoticed = hidden[:, :, None] * _WEIGHTS

    def at(factor: float) -> NDArray[np.float32]:
        return np.asarray(np.round(factor * unnoticed / steps) * steps, dtype=np.float32)

    allowed = _MEAN_SQUARE_CHANGE * 64 * texture.size
    low, high = 0.0, 2 * _LARGEST_STRENGTH  # The first try is the largest strength.
    for _ in range(12):
        middle = (low + high) / 2
        if middle > _LARGEST_STRENGTH or np.sum(at(middle) ** 2, dtype=np.float64) > allowed:
            high = middle
        else:
            low = middle
    return at(low)
