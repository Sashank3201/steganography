"""Statistical attacks on last-bit hiding in pixels. None of them needs any training.

Overwriting a last bit turns 6 into 7 or 7 into 6, but never 7 into 8. This asymmetry is what all
three attacks exploit.
"""

import math
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray


def chance_of_even_pairs(values: NDArray[np.uint8]) -> float:
    """Chi-square attack (Westfeld and Pfitzmann, 1999).

    If every last bit is random, the values of each pair (0 and 1, 2 and 3, ...) occur about
    equally often. Return how likely differences as large as the ones found would then be. In a
    clean photo they are far too large, so the result is close to 0. The attack only works if
    nearly all pixels are used.
    """
    pairs = np.bincount(values.reshape(-1), minlength=256).reshape(-1, 2)
    totals = pairs.sum(axis=1)
    pairs, totals = pairs[totals > 0], totals[totals > 0]
    return chi_square_chance(float(((pairs[:, 0] - pairs[:, 1]) ** 2 / totals).sum()), len(pairs))


def chi_square_chance(statistic: float, degrees: int) -> float:
    """Return the chance of a chi-square value at least this large (Wilson-Hilferty formula)."""
    spread = 2 / (9 * degrees)
    deviation = ((statistic / degrees) ** (1 / 3) - (1 - spread)) / math.sqrt(spread)
    return math.erfc(deviation / math.sqrt(2)) / 2


def rs_estimate(pixels: NDArray[np.uint8]) -> float:
    """RS analysis (Fridrich, Goljan and Du, 2001): estimate the share of overwritten last bits.

    Change some pixels of a small group and see whether the group gets rougher (R, regular) or
    smoother (S, singular). In a clean photo it hardly matters whether the change is 6 <-> 7 or
    7 <-> 8. Hidden bits have already used up the first kind, so the two drift apart. How far tells
    how much is hidden. Close to 100% the equation has no stable solution.
    """
    planes = np.atleast_3d(pixels).astype(np.int16)
    if min(planes.shape[:2]) < 4:
        return 0.0
    return float(np.mean([_rs_of_plane(planes[:, :, i]) for i in range(planes.shape[2])]))


def _rs_of_plane(plane: NDArray[np.int16]) -> float:
    # The same counts for the image with every last bit flipped give the second pair of points.
    same_now, shifted_now = _regular_minus_singular(plane)
    same_flipped, shifted_flipped = _regular_minus_singular(plane ^ 1)

    a = 2 * (same_flipped + same_now)
    b = shifted_now - shifted_flipped - same_flipped - 3 * same_now
    c = same_now - shifted_now
    if abs(a) < 1e-9:
        root = -c / b if b else 0.0
    else:
        distance = math.sqrt(max(0.0, b * b - 4 * a * c))
        root = min((-b + distance) / (2 * a), (-b - distance) / (2 * a), key=abs)
    return root / (root - 0.5) if root != 0.5 else 1.0


def _regular_minus_singular(plane: NDArray[np.int16]) -> tuple[float, float]:
    """Return R - S for flipping pairs like 6 <-> 7, and for shifted pairs like 7 <-> 8."""
    results = [_count_along_rows(plane), _count_along_rows(plane.T)]
    return sum(same for same, _ in results) / 2, sum(shifted for _, shifted in results) / 2


def _count_along_rows(plane: NDArray[np.int16]) -> tuple[float, float]:
    """Look at every four neighbours in a row, and change the two in the middle."""
    first, second, third, fourth = (plane[:, i : plane.shape[1] - 3 + i] for i in range(4))

    def roughness(second: NDArray[np.int16], third: NDArray[np.int16]) -> NDArray[np.int16]:
        rough: NDArray[np.int16] = abs(second - first) + abs(third - second) + abs(fourth - third)
        return rough

    def regular_minus_singular(changed: NDArray[np.int16]) -> float:
        return float(np.mean(changed > before) - np.mean(changed < before))

    before = roughness(second, third)
    return (
        regular_minus_singular(roughness(second ^ 1, third ^ 1)),
        regular_minus_singular(roughness(((second + 1) ^ 1) - 1, ((third + 1) ^ 1) - 1)),
    )


class Estimate(NamedTuple):
    share: float
    margin: float
    """How far off the share may easily be (one standard error)."""


def weighted_stego_estimate(pixels: NDArray[np.uint8]) -> Estimate:
    """Weighted stego analysis (Fridrich and Goljan, 2004): another estimate of the same share.

    Predict each pixel from its neighbours. In a clean photo, the error has nothing to do with the
    last bit. Overwriting last bits makes odd pixels slightly too bright and even ones slightly too
    dark. Averaged over many pixels, this shows even if only one in a hundred is affected.
    """
    planes = np.atleast_3d(pixels).astype(np.float32)
    if min(planes.shape[:2]) < 3:
        return Estimate(0.0, math.inf)
    middle = planes[1:-1, 1:-1]
    sides = np.stack([planes[:-2, 1:-1], planes[2:, 1:-1], planes[1:-1, :-2], planes[1:-1, 2:]])
    corners = np.stack([planes[:-2, :-2], planes[:-2, 2:], planes[2:, :-2], planes[2:, 2:]])
    predicted = (2 * sides.sum(axis=0) - corners.sum(axis=0)) / 4
    # Smooth areas are predicted best, so they count the most. All eight neighbours have to be
    # smooth: beside a thin drawn line, the four sides can be equal and the prediction still wrong.
    # Clipped pixels say nothing.
    variance = np.concatenate([sides, corners]).var(axis=0)
    weights = np.where((middle > 0) & (middle < 255), 1 / (5 + variance), 0)
    if not weights.any():
        return Estimate(0.0, math.inf)
    direction = np.where(middle % 2 == 1, 1, -1)
    evidence = 2 * weights * direction * (middle - predicted)
    total = weights.sum()
    return Estimate(float(evidence.sum() / total), float(np.sqrt((evidence**2).sum()) / total))
