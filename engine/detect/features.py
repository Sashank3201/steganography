"""Turn a JPEG into numbers that show traces of hidden data, for the detectors to judge.

Only brightness is looked at, so greyscale and colour pictures give the same kind of numbers.
"""

import numpy as np
from numpy.typing import NDArray

from engine.carriers.jpeg_dct import WAVES
from engine.carriers.jpeg_file import JpegImage
from engine.detect.sampling import windows
from engine.errors import CarrierError

# How many blocks to look at in one go: about a megapixel.
_WINDOW = 16_000

# Frequencies that are rarely zero, as (row, column). The first nine get their own histograms.
_FREQUENT = [(0, 1), (1, 0), (2, 0), (1, 1), (0, 2), (0, 3), (1, 2), (2, 1), (3, 0)]
_FREQUENT_TOO = [(4, 0), (3, 1), (2, 2), (1, 3), (0, 4)]


def histogram_features(image: JpegImage) -> NDArray[np.float32]:
    """Describe how often coefficients take each value, compared to what would be natural.

    Two things show what is natural. A copy of the picture that is moved by half a block and
    compressed again has the same content but no traces of the hiding ("calibration"). And in a
    clean photo, a value and its negative are equally common.
    """
    steps = image.luma_steps
    parts = [
        _histogram_features(part.astype(np.int64), steps) for part in windows(_luma(image), _WINDOW)
    ]
    return np.asarray(np.mean(parts, axis=0), dtype=np.float32)


def _histogram_features(values: NDArray[np.int64], steps: NDArray[np.int64]) -> NDArray[np.float64]:
    actual = _describe(values)
    expected = _describe(_moved_and_compressed_again(values, steps))
    histograms = actual[:112]
    opposite = [histograms[:13], *histograms[13:].reshape(9, 11)]
    return np.concatenate(
        [actual - expected, *(h[len(h) // 2 + 1 :] - h[: len(h) // 2][::-1] for h in opposite)]
    )


def filter_features(image: JpegImage) -> NDArray[np.float32]:
    """Describe how strongly fine patterns respond everywhere in the picture.

    This is the DCTR feature set (Holub and Fridrich, 2015), reduced to the fine patterns, which
    carry nearly all of the information. Slide each pattern over the decompressed picture and
    count how strong the responses are, separately for each position relative to the 8x8 blocks.
    """
    steps = image.luma_steps
    parts = [
        _filter_features(part.astype(np.int64), steps) for part in windows(_luma(image), _WINDOW)
    ]
    return np.asarray(np.mean(parts, axis=0), dtype=np.float32)


def _filter_features(values: NDArray[np.int64], steps: NDArray[np.int64]) -> NDArray[np.float32]:
    pixels = _to_pixels(values, steps).astype(np.float32)
    # Coarser compression leaves stronger responses. This makes them comparable.
    pixels /= np.float32(steps.mean() / 7.2)
    height, width = ((side - 8) // 8 for side in pixels.shape)
    waves = WAVES.astype(np.float32)

    # Positions the same distance from a block's edges behave alike: 25 groups instead of 64.
    distance = np.minimum(np.arange(8), 8 - np.arange(8))
    group = (5 * distance[:, None] + distance).reshape(-1)
    grouping = (group == np.arange(25)[:, None]).astype(np.float32)

    features = []
    for column in range(1, 8):
        across = _slide(pixels.T, waves[column], 8 * width).T
        # Fine patterns only: there the picture itself is weak, and changes stand out the most.
        for row in range(8 - column, 8):
            response = np.abs(_slide(across, waves[row], 8 * height))
            levels = np.minimum(np.rint(response), 4).astype(np.uint8)
            by_position = levels.reshape(height, 8, width, 8).transpose(1, 3, 0, 2).reshape(64, -1)
            counts = np.stack([np.count_nonzero(by_position == i, axis=1) for i in range(5)], 1)
            grouped = grouping @ counts.astype(np.float32)
            # The five shares add up to 1, so the last one would tell nothing new.
            features.append((grouped / grouped.sum(axis=1, keepdims=True))[:, :4])
    return np.concatenate(features).reshape(-1)


def _slide(
    values: NDArray[np.float32], wave: NDArray[np.float32], length: int
) -> NDArray[np.float32]:
    """Multiply every eight neighbouring rows by the wave and add them up."""
    total: NDArray[np.float32] = values[:length] * wave[0]
    for i in range(1, 8):
        total += values[i : i + length] * wave[i]
    return total


def _luma(image: JpegImage) -> NDArray[np.int16]:
    values = image.components[0]
    if min(values.shape[:2]) < 3:  # The moved copy is one block smaller and needs neighbours, too.
        raise CarrierError("This image is too small to analyze.")
    return values


def _to_pixels(values: NDArray[np.int64], steps: NDArray[np.int64]) -> NDArray[np.float64]:
    blocks: NDArray[np.float64] = WAVES.T @ (values * steps) @ WAVES
    return blocks.transpose(0, 2, 1, 3).reshape(blocks.shape[0] * 8, -1)


def _moved_and_compressed_again(
    values: NDArray[np.int64], steps: NDArray[np.int64]
) -> NDArray[np.int64]:
    pixels = _to_pixels(values, steps)[4:-4, 4:-4]
    blocks = pixels.reshape(len(pixels) // 8, 8, -1, 8).transpose(0, 2, 1, 3)
    return np.round(WAVES @ blocks @ WAVES.T / steps).astype(np.int64)


def _describe(values: NDArray[np.int64]) -> NDArray[np.float64]:
    return np.concatenate(
        [
            _shares(values.reshape(-1, 64)[:, 1:], 6),
            *(_shares(values[:, :, row, column], 5) for row, column in _FREQUENT),
            _next_to_each_other(values),
            _transitions(values),
        ]
    )


def _shares(values: NDArray[np.int64], limit: int) -> NDArray[np.float64]:
    """Return how common each value from -limit to limit is. Larger ones count as the limit."""
    clipped = np.clip(values, -limit, limit) + limit
    return np.bincount(clipped.reshape(-1), minlength=2 * limit + 1) / values.size


def _next_to_each_other(values: NDArray[np.int64]) -> NDArray[np.float64]:
    """Return how common each pair of values is, for the same frequency in neighbouring blocks."""
    rows, columns = np.array(_FREQUENT + _FREQUENT_TOO).T
    clipped = np.clip(values[:, :, rows, columns], -2, 2) + 2
    pairs = [
        (clipped[:, :-1] * 5 + clipped[:, 1:]).reshape(-1),
        (clipped[:-1] * 5 + clipped[1:]).reshape(-1),
    ]
    return np.bincount(np.concatenate(pairs), minlength=25) / sum(len(pair) for pair in pairs)


def _transitions(values: NDArray[np.int64]) -> NDArray[np.float64]:
    """Return how one difference between neighbouring coefficients predicts the next (Shi, 2006)."""
    sizes = np.abs(values).transpose(0, 2, 1, 3).reshape(values.shape[0] * 8, -1)
    height, width = sizes.shape
    total = np.zeros((9, 9))
    # Right, down, down-right and down-left.
    for flip, down, right in ((1, 0, 1), (1, 1, 0), (1, 1, 1), (-1, 1, 1)):
        area = sizes[:, ::flip]
        change = area[: height - down, : width - right] - area[down:, right:]
        change = np.clip(change, -4, 4) + 4
        first = change[: change.shape[0] - down, : change.shape[1] - right]
        second = change[down:, right:]
        counts = np.bincount((first * 9 + second).reshape(-1), minlength=81).reshape(9, 9)
        total += counts / np.maximum(counts.sum(axis=1, keepdims=True), 1)
    return total.reshape(-1) / 4
