"""Hide bits in a JPEG's DCT coefficients, the numbers the file actually stores.

JstegCarrier is the simple classic: it holds many bits but is easy to detect.
AdaptiveCarrier knows how noticeable each change would be, so that the coding can avoid the worst.
QimCarrier holds few bits and changes more, but they survive recompression.
"""

import os

import numpy as np
from numpy.typing import NDArray

from engine.carriers.base import Carrier
from engine.carriers.jpeg_file import MAX_COEFFICIENT, JpegImage


class JstegCarrier(Carrier):
    """One bit in the last bit of each coefficient (JSteg).

    Zeros are skipped because they are what makes a JPEG small, and ones because they would turn
    into zeros. All other values only ever change into each other, so the receiver finds exactly
    the same slots. Each block's average brightness is left alone because blocks would show.
    """

    def __init__(self, image: JpegImage) -> None:
        self._image = image
        self._values = np.concatenate([component.reshape(-1) for component in image.components])
        # Clearing the last bit of the lowest value would give one too low to be saved.
        usable = (self._values >> 1 != 0) & (self._values > -MAX_COEFFICIENT)
        usable[::64] = False
        self._usable = np.flatnonzero(usable)
        self.n_slots = len(self._usable)

    def read(self, slots: NDArray[np.int64]) -> NDArray[np.uint8]:
        return (self._values[self._usable[slots]] & 1).astype(np.uint8)

    def write(self, slots: NDArray[np.int64], bits: NDArray[np.uint8]) -> None:
        positions = self._usable[slots]
        self._values[positions] = (self._values[positions] & ~1) | bits

    def to_bytes(self) -> bytes:
        start = 0
        for component in self._image.components:
            component[:] = self._values[start : start + component.size].reshape(component.shape)
            start += component.size
        return self._image.to_bytes()


# The most bits to hide for each brightness coefficient that is not zero. At this rate, a detector
# trained for exactly this case is right in 58% of all cases, where 50% would be a coin toss (see
# benchmarks/detection.py). Above it, the rate climbs quickly.
BITS_PER_NONZERO = 0.15


class AdaptiveCarrier(Carrier):
    """One bit in the last bit of every brightness coefficient, zeros included, at a price.

    Changes disappear in hair, leaves or gravel but stand out in a clear sky. So a change costs
    more the calmer its block and the blocks around it are, and the larger the step is by which
    the picture changes. This is the idea behind UERD (Guo and others, 2015).

    Only the sender needs the costs. Unlike in JSteg, a bit is changed by adding or subtracting 1
    at random, which avoids the telltale pairs of values that only ever change into each other.
    """

    def __init__(self, image: JpegImage) -> None:
        self._image = image
        luma, steps = image.components[0], image.luma_steps
        self._values = luma.reshape(-1)
        self.n_slots = luma.shape[0] * luma.shape[1] * 63
        self._nonzero = int(np.count_nonzero(luma)) - int(np.count_nonzero(luma[:, :, 0, 0]))

        strength = np.abs(luma.astype(np.int64)) * steps
        strength[:, :, 0, 0] = 0  # A block's average brightness says nothing about its texture.
        padded = np.pad(strength.sum(axis=(2, 3)), 1, mode="edge")
        nearby = np.lib.stride_tricks.sliding_window_view(padded, (3, 3)).sum(axis=(2, 3))
        # The block itself counts four times as much as each of its eight neighbours.
        busyness = np.maximum(nearby + 3 * padded[1:-1, 1:-1], 0.01)
        self._costs = (steps / busyness[:, :, None, None]).astype(np.float32).reshape(-1)

    @property
    def budget(self) -> int:
        return int(self._nonzero * BITS_PER_NONZERO)

    def costs(self, slots: NDArray[np.int64]) -> NDArray[np.float32]:
        costs: NDArray[np.float32] = self._costs[self._positions(slots)]
        return costs

    def read(self, slots: NDArray[np.int64]) -> NDArray[np.uint8]:
        return (self._values[self._positions(slots)] & 1).astype(np.uint8)

    def write(self, slots: NDArray[np.int64], bits: NDArray[np.uint8]) -> None:
        positions = self._positions(slots)
        changed = positions[(self._values[positions] & 1) != bits]
        coins = np.frombuffer(os.urandom(len(changed) // 8 + 1), dtype=np.uint8)
        change = 2 * np.unpackbits(coins)[: len(changed)].astype(np.int16) - 1
        values = self._values[changed]
        change[values >= MAX_COEFFICIENT] = -1
        change[values <= -MAX_COEFFICIENT] = 1
        self._values[changed] = values + change

    def to_bytes(self) -> bytes:
        return self._image.to_bytes()

    def _positions(self, slots: NDArray[np.int64]) -> NDArray[np.int64]:
        # The first of the 64 values in each block, its average brightness, is not a slot.
        return slots + slots // 63 + 1


# QIM settings. Changing any of these makes existing messages unreadable.
#
# Middle frequencies: lower ones are easier to see, higher ones are the first to be lost. The
# spacing is the step that standard JPEG tables use at quality 50. Recompression moves a value by
# at most half of its own step, so with any smaller step the value stays closest to its multiple.
_ROWS, _COLUMNS = np.array([(2, 0), (1, 1), (0, 2), (1, 2), (2, 1), (3, 0)]).T
_SPACING = np.array([14, 12, 10, 14, 13, 14])

# Row u holds the samples of the u-th cosine wave, so W.T @ block @ W turns frequencies into pixels.
WAVES = np.cos((2 * np.arange(8) + 1) * np.arange(8)[:, None] * np.pi / 16) / 2
WAVES[0] /= np.sqrt(2)


class QimCarrier(Carrier):
    """One bit in each of six brightness frequencies of every block (quantization index modulation).

    An even multiple of the spacing means 0 and an odd one means 1. Recompression moves a value a
    little, but it stays closest to the same multiple.
    """

    def __init__(self, image: JpegImage) -> None:
        self._image = image
        luma = image.components[0]
        # Blocks cut off by the picture's edge are filled in differently by every program.
        rows, columns = min(image.height // 8, len(luma)), min(image.width // 8, luma.shape[1])
        self._luma = luma[:rows, :columns]
        self._original = self._luma[:, :, _ROWS, _COLUMNS] * image.luma_steps[_ROWS, _COLUMNS]
        self._values = self._original.copy()
        self.n_slots = self._values.size

    def read(self, slots: NDArray[np.int64]) -> NDArray[np.float64]:
        multiples = self._values.reshape(-1)[slots] / _SPACING[slots % len(_SPACING)]
        # 0 at even multiples, 1 at odd ones, and in between a measure of how sure we can be.
        values: NDArray[np.float64] = (1 - np.cos(np.pi * multiples)) / 2
        return values

    def write(self, slots: NDArray[np.int64], bits: NDArray[np.uint8]) -> None:
        spacing = _SPACING[slots % len(_SPACING)]
        multiples = self._values.reshape(-1)[slots] / spacing
        nearest = 2 * np.round((multiples - bits) / 2).astype(np.int64) + bits
        self._values.reshape(-1)[slots] = nearest * spacing

    def to_bytes(self) -> bytes:
        # A heavily compressed cover has steps too coarse to express the values we need.
        for row, column, spacing in zip(_ROWS, _COLUMNS, _SPACING, strict=True):
            self._image.refine_luma_step(row, column, largest=spacing / 4)
        rows, columns = np.nonzero((self._values != self._original).any(axis=2))
        before = self._brightness(rows, columns)

        coefficients = np.round(self._values / self._image.luma_steps[_ROWS, _COLUMNS])
        self._luma[:, :, _ROWS, _COLUMNS] = np.clip(coefficients, -MAX_COEFFICIENT, MAX_COEFFICIENT)
        self._make_room(rows, columns, *before)
        return self._image.to_bytes()

    def _brightness(
        self, rows: NDArray[np.int64], columns: NDArray[np.int64]
    ) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
        """Return the lowest and highest pixel value of each block, before clipping."""
        frequencies = (self._luma[rows, columns] * self._image.luma_steps).astype(np.float32)
        waves = WAVES.astype(np.float32)
        pixels = waves.T @ frequencies @ waves + 128
        return pixels.min(axis=(1, 2)), pixels.max(axis=(1, 2))

    def _make_room(
        self,
        rows: NDArray[np.int64],
        columns: NDArray[np.int64],
        darkest_before: NDArray[np.float32],
        brightest_before: NDArray[np.float32],
    ) -> None:
        """Darken or brighten blocks where the change would go beyond white or black.

        Pixels stop at 255, so on a white page the bright half of a pattern would be cut off, and
        the hidden bit with it. Making room for half of what sticks out protects the bits as well
        as making room for all of it, and shows much less. What the original already cut off is
        left as it was.
        """
        darkest, brightest = self._brightness(rows, columns)
        above = np.maximum(0, brightest - np.maximum(255, brightest_before))
        below = np.maximum(0, np.minimum(0, darkest_before) - darkest)
        # The average is stored as 8 times the brightness, in units of its own step.
        shift = (below - above) / 2 * 8 / self._image.luma_steps[0, 0]
        averages = self._luma[rows, columns, 0, 0] + np.sign(shift) * np.ceil(np.abs(shift))
        self._luma[rows, columns, 0, 0] = np.clip(averages, -MAX_COEFFICIENT, MAX_COEFFICIENT)
