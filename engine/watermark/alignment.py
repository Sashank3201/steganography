"""Lay a leaked picture over the original, even if it was cropped, resized or rotated."""

from collections.abc import Iterator
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray

from engine.watermark.features import ENOUGH_PIXELS, find_features, match
from engine.watermark.marks import FREQUENCIES, Original, frequencies_of

_FEWEST_MATCHES = 8

# How well two pictures agree if they certainly show the same thing, and if they also fit so
# precisely (to about a quarter of a pixel) that there is no need to look for anything better.
_SAME_PICTURE = 0.5
_PRECISE = 0.98


@dataclass(frozen=True)
class Overlay:
    """The leak as seen through the blocks of the original."""

    frequencies: NDArray[np.float32]
    covered: NDArray[np.bool_]
    """Which blocks of the original the leak shows completely."""
    agreement: float
    """1 if both show exactly the same picture, about 0 if they have nothing in common."""


def lay_over(original: Original, leak: NDArray[np.float32]) -> Overlay:
    """Find the best way to lay a leak, given as brightness, over the original."""
    best = _best_overlay(original, leak)
    if best.agreement < _SAME_PICTURE:  # Maybe it was mirrored.
        mirrored = _best_overlay(original, np.ascontiguousarray(leak[:, ::-1]))
        best = max(best, mirrored, key=lambda overlay: overlay.agreement)
    return best


def _best_overlay(original: Original, leak: NDArray[np.float32]) -> Overlay:
    overlays = []
    for movement in _movements(original, leak):
        overlays.append(_overlay(original, leak, movement))
        if overlays[-1].agreement > _PRECISE:
            break
    return max(overlays, key=lambda overlay: overlay.agreement)


def _movements(original: Original, leak: NDArray[np.float32]) -> Iterator[NDArray[np.float64]]:
    """Yield guesses, as 3x3 matrices, for how the leak has to be moved onto the original."""
    # The simplest guess needs no features: the whole picture, perhaps resized. Sizes count from
    # the edge of the first pixel but coordinates from its centre, hence the extra shift.
    height, width = original.brightness.shape
    x, y = width / leak.shape[1], height / leak.shape[0]
    yield np.array([[x, 0, (x - 1) / 2], [0, y, (y - 1) / 2], [0, 0, 1]])

    # In a large screenshot, the picture can be a small part, which needs a closer look.
    closer = min(max(leak.size / original.brightness.size, 1), 2)
    here, there = match(find_features(leak, int(closer * ENOUGH_PIXELS)), original.features)
    if len(here) < _FEWEST_MATCHES:
        return
    # The more freedom a movement has, the more a few wrong matches distort it. So try moving,
    # turning and resizing first, then also stretching, then also tilting.
    for estimate in (cv2.estimateAffinePartial2D, cv2.estimateAffine2D):
        flat, _ = estimate(here, there, ransacReprojThreshold=2, maxIters=5000, confidence=0.9999)
        if flat is not None:
            yield np.vstack([flat, [0, 0, 1]])
    tilted, _ = cv2.findHomography(
        here, there, cv2.USAC_MAGSAC, ransacReprojThreshold=2, maxIters=10_000, confidence=0.9999
    )
    if tilted is not None:
        yield np.asarray(tilted, dtype=np.float64)


def _overlay(
    original: Original, leak: NDArray[np.float32], movement: NDArray[np.float64]
) -> Overlay:
    height, width = original.brightness.shape
    moved = cv2.warpPerspective(leak, movement, (width, height), flags=cv2.INTER_CUBIC)
    everywhere = np.ones(leak.shape, dtype=np.uint8)
    inside = cv2.warpPerspective(everywhere, movement, (width, height), flags=cv2.INTER_NEAREST)
    rows, columns = height // 8, width // 8
    blocks = inside[: 8 * rows, : 8 * columns].reshape(rows, 8, columns, 8)
    covered = blocks.min(axis=(1, 3), initial=1) > 0
    frequencies = frequencies_of(np.asarray(moved, dtype=np.float32))
    agreement = _agreement(original.frequencies[covered], frequencies[covered])
    return Overlay(frequencies, covered, agreement)


def _agreement(first: NDArray[np.float32], second: NDArray[np.float32]) -> float:
    """Return the correlation between two lists of blocks, averaged over the frequencies."""
    if len(first) < FREQUENCIES:
        return -1.0
    energies = np.sum(first**2, axis=0) * np.sum(second**2, axis=0)
    return float(np.mean(np.sum(first * second, axis=0) / np.sqrt(np.maximum(energies, 1e-6))))
