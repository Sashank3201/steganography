"""Find places in a picture, such as corners and blobs, that look the same at any size and angle."""

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray

_DETECTOR = cv2.SIFT.create(contrastThreshold=0.005, enable_precise_upscale=True)
_MATCHER = cv2.BFMatcher(cv2.NORM_L2)
_FEATURES = 2000
_SMALLEST_SIDE = 16

# A match counts only if the second-best one is clearly worse. Otherwise, it is a guess.
_AMBIGUOUS = 0.8

ENOUGH_PIXELS = 750_000
"""More would take longer and need more memory, without making the result more precise."""

_NO_POINTS = np.empty((0, 2), dtype=np.float32)


@dataclass(frozen=True)
class Features:
    points: NDArray[np.float32]
    """The x and y coordinate of each feature."""
    descriptions: NDArray[np.float32]


def find_features(picture: NDArray[np.float32], pixels: int = ENOUGH_PIXELS) -> Features:
    """Find the features of a picture given as brightness, after shrinking it to this size."""
    height, width = picture.shape
    scale = min(1.0, (pixels / picture.size) ** 0.5)
    small = (round(width * scale), round(height * scale))
    if min(small) >= _SMALLEST_SIDE:
        shrunk = cv2.resize(picture, small, interpolation=cv2.INTER_AREA)
        grey = np.clip(np.round(shrunk), 0, 255).astype(np.uint8)
        chosen = _choose(_DETECTOR.detect(grey, None))
        if chosen:
            chosen, descriptions = _DETECTOR.compute(grey, chosen)
            # Coordinates refer to the centres of pixels, so they do not simply scale.
            points = np.array([feature.pt for feature in chosen]) + 0.5
            points = points * [width / small[0], height / small[1]] - 0.5
            return Features(points.astype(np.float32), np.asarray(descriptions, np.float32))
    return Features(_NO_POINTS, np.empty((0, 128), dtype=np.float32))


def _choose(found: Sequence[cv2.KeyPoint]) -> Sequence[cv2.KeyPoint]:
    """Pick clear features of every size.

    On a page of text, the clearest ones are all single letters, which look alike. Larger features
    show words and lines, and those are different everywhere.
    """
    sizes = np.array([np.floor(np.log2(feature.size)) for feature in found])
    clearness = np.array([feature.response for feature in found])
    chosen: list[cv2.KeyPoint] = []
    kinds = np.unique(sizes)[::-1]
    for index, kind in enumerate(kinds):
        share = (_FEATURES - len(chosen)) // (len(kinds) - index)
        same_size = np.flatnonzero(sizes == kind)
        best = same_size[np.argsort(-clearness[same_size], kind="stable")][:share]
        chosen += [found[i] for i in best]
    return chosen


def match(first: Features, second: Features) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """Return where each feature that appears in both pictures is in the first and the second."""
    if min(len(first.points), len(second.points)) < 2:
        return _NO_POINTS, _NO_POINTS
    pairs = _MATCHER.knnMatch(first.descriptions, second.descriptions, k=2)
    clear = [best for best, other in pairs if best.distance < _AMBIGUOUS * other.distance]
    return (
        first.points[[pair.queryIdx for pair in clear]],
        second.points[[pair.trainIdx for pair in clear]],
    )
