"""Find out whose copy a leaked picture was made from."""

import io
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image

from engine.errors import UnmarkableError
from engine.pictures import brightness
from engine.watermark.alignment import Overlay, lay_over
from engine.watermark.marks import Original, frequencies_of

MAX_FALSE_MATCH = 1e-6
"""The highest risk of naming somebody by accident, over all recipients together."""

_LEAST_PSNR = 40.0
_CHECK_QUALITY = 50

# How many places the evidence tells apart along the longer side, and how many blocks each of them
# has in each direction at least. Smaller ones hold too little of a mark to say anything.
_PLACES = 24
_LEAST_BLOCKS = 4


@dataclass(frozen=True)
class Score:
    """How well one recipient's mark fits the leak."""

    mark_id: int
    strength: float
    """How much of the mark is left: 1 if it is untouched, 0.5 if two copies were blended."""
    sigmas: float
    """How far the fit is above what chance would give, in standard deviations."""
    false_match_probability: float
    """The risk that any innocent recipient would fit this well. An upper limit, not a guess."""

    @property
    def is_match(self) -> bool:
        return self.false_match_probability <= MAX_FALSE_MATCH


@dataclass(frozen=True)
class Trace:
    scores: list[Score]
    """All recipients, the best fit first."""
    visible: float
    """How much of the original the leak shows, from 0 to 1."""
    evidence: NDArray[np.float32]
    """Where the marks of the matches were found: a coarse grid over the original. Each place says
    how much of them is left there, from 0 to 1."""

    @property
    def matches(self) -> list[Score]:
        """The recipients whose copies the leak was made from. Usually one, or nobody."""
        return [score for score in self.scores if score.is_match]


def trace(original: Original, leak: bytes, key: bytes, mark_ids: Sequence[int]) -> Trace:
    """Compare a leak from an untrusted source with every recipient's mark."""
    overlay = lay_over(original, brightness(leak))
    return _score(original, overlay, key, mark_ids)


def check_copy(original: Original, copy: bytes, key: bytes, mark_id: int) -> None:
    """Raise UnmarkableError unless a copy looks like the original and can be traced.

    It has to be traceable even after saving it as JPEG at quality 50.
    """
    picture = brightness(copy)
    error = np.mean((picture - original.brightness) ** 2, dtype=np.float64)
    if error > 255**2 / 10 ** (_LEAST_PSNR / 10):
        raise UnmarkableError("The mark would be visible in this image.")

    buffer = io.BytesIO()
    grey = np.clip(np.round(picture), 0, 255).astype(np.uint8)
    Image.fromarray(grey).save(buffer, "JPEG", quality=_CHECK_QUALITY)
    after = frequencies_of(brightness(buffer.getvalue()))
    overlay = Overlay(after, np.ones(after.shape[:2], dtype=np.bool_), agreement=1)
    if not _score(original, overlay, key, [mark_id]).matches:
        raise UnmarkableError("This image is too small or too plain to carry a hidden mark.")


def _score(original: Original, overlay: Overlay, key: bytes, mark_ids: Sequence[int]) -> Trace:
    evidence, expected = _evidence(original, overlay)
    untouched = float(np.sum(expected, dtype=np.float64))
    # Whatever the leak looks like, an innocent recipient's signs are independent coin tosses. So
    # the sum of evidence times signs is a random walk with this typical distance from zero, and
    # by Hoeffding's inequality, it goes t times as far with a probability below exp(-t^2 / 2).
    typical = float(np.sqrt(np.sum(evidence**2, dtype=np.float64)))
    scores = []
    for mark_id in mark_ids:
        fit = float(np.sum(evidence * original.signs(key, mark_id), dtype=np.float64))
        sigmas = fit / typical if typical else 0.0
        chance = np.exp(-(max(sigmas, 0) ** 2) / 2) * len(mark_ids)
        scores.append(
            Score(mark_id, fit / untouched if untouched else 0.0, sigmas, float(min(chance, 1)))
        )
    scores.sort(key=lambda score: score.sigmas, reverse=True)
    signs = [original.signs(key, score.mark_id) for score in scores if score.is_match]
    visible = float(overlay.covered.mean()) if overlay.covered.size else 0.0
    return Trace(scores, visible, _by_place(evidence, expected, signs))


def _by_place(
    evidence: NDArray[np.float32], expected: NDArray[np.float32], signs: list[NDArray[np.int8]]
) -> NDArray[np.float32]:
    """Add up the blocks of each place, and compare the sum with the one of an untouched copy."""
    rows, columns = expected.shape
    shrink = min(1 / _LEAST_BLOCKS, _PLACES / max(rows, columns, 1))
    size = (max(1, round(columns * shrink)), max(1, round(rows * shrink)))
    if not signs:
        return np.zeros(size[::-1], dtype=np.float32)
    fits = np.sum(evidence * np.sum(signs, axis=0), axis=2)
    spread = np.sum(evidence**2, axis=2) * len(signs)
    fit, full, variance = (
        cv2.resize(values.astype(np.float32), size, interpolation=cv2.INTER_AREA)
        for values in (fits, expected, spread)
    )
    # Only what is clearly more than chance counts, twice its typical distance from zero.
    chance = 2 * np.sqrt(variance * size[0] * size[1] / expected.size)
    return np.asarray(np.clip((fit - chance) / np.maximum(full, 1e-6), 0, 1), dtype=np.float32)


def _evidence(
    original: Original, overlay: Overlay
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """Return how much every frequency of every block speaks for a plus rather than a minus.

    Also return what this adds up to in each block, for the signs of an untouched copy.
    """
    covered = overlay.covered.astype(np.float32)[:, :, None]
    before, after = original.frequencies * covered, overlay.frequencies * covered
    # Editing can make a frequency stronger or weaker, for example by raising the contrast.
    gain = np.sum(before * after, axis=(0, 1)) / np.maximum(np.sum(before**2, axis=(0, 1)), 1e-6)
    difference = after - gain * before
    # What is left besides the mark is noise. Where there is much of it, the evidence is weak.
    noise = np.mean(difference**2, axis=2)
    if noise.size:
        nearby = cv2.blur(covered, (3, 3), borderType=cv2.BORDER_CONSTANT)
        noise = cv2.blur(noise, (3, 3), borderType=cv2.BORDER_CONSTANT) / np.maximum(nearby, 0.1)
    weight = original.expected * gain / np.maximum(noise, 1)[:, :, None]
    return difference * weight, np.sum(weight * original.expected * gain * covered, axis=2)
