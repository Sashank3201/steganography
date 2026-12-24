"""Judge how suspicious an image is. This is the detector's front door."""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from engine.carriers.jpeg_file import START_OF_IMAGE, JpegImage
from engine.carriers.png_lsb import PNG_SIGNATURE, PngCarrier
from engine.detect.features import filter_features, histogram_features
from engine.detect.models import CleanScores, LinearModel, TreeModel, load_arrays
from engine.detect.sampling import windows
from engine.detect.statistics import chance_of_even_pairs, rs_estimate, weighted_stego_estimate
from engine.errors import CarrierError
from engine.stego import carries_robust_message

DETECTORS_FILE = Path(__file__).parent / "detectors.npz"

# There is one pair of JPEG detectors around each of these qualities. An image is judged by the ones
# whose average brightness step (of the standard tables) comes closest to its own.
MEAN_STEPS = {75: 29.03, 85: 17.33, 90: 11.5, 95: 5.77, 98: 2.36}

# How many pixels to look at in one go.
_WINDOW = 1_000_000

# Below this chance, it is safe to say that the last bits of an image are not all random.
_SMALLEST_REAL_CHANCE = 0.001

# No clean photo tested had a larger margin. Pages and drawings do, and get arbitrary estimates.
_LARGEST_USEFUL_MARGIN = 0.05


@dataclass(frozen=True)
class Check:
    name: str
    suspicion: float | None
    """The share of clean photos that look less suspicious, or None if this check cannot tell."""
    finding: str


@dataclass(frozen=True)
class Report:
    suspicion: float
    """The share of clean photos that look less suspicious, taking all checks together.

    This is not the probability that the image hides something. That also depends on how common
    such images are where this one comes from.
    """
    checks: tuple[Check, ...]


def analyze(image: bytes) -> Report:
    """Look for traces of hidden data in a PNG or JPEG file."""
    if image.startswith(PNG_SIGNATURE):
        return _analyze_pixels(PngCarrier.from_bytes(image).pixels)
    if image.startswith(START_OF_IMAGE):
        return _analyze_coefficients(JpegImage.from_bytes(image))
    raise CarrierError("This file is not a PNG or JPEG image.")


@cache
def load_detectors() -> Mapping[str, NDArray[Any]]:
    return load_arrays(DETECTORS_FILE)


def pixel_scores(pixels: NDArray[np.uint8]) -> dict[str, float | None]:
    """Return the raw score of each check for PNG images, or None where it cannot tell."""
    parts = windows(pixels, _WINDOW)
    estimates = [weighted_stego_estimate(part) for part in parts]
    # The usual way to combine measurements: the smaller the margin of error, the more it counts.
    trust = np.array([1 / estimate.margin**2 for estimate in estimates])
    share = float(trust @ [estimate.share for estimate in estimates] / max(trust.sum(), 1e-9))
    chance = chance_of_even_pairs(np.concatenate([part.reshape(-1) for part in parts]))
    return {
        "weighted": share if trust.sum() >= 1 / _LARGEST_USEFUL_MARGIN**2 else None,
        "rs": float(np.mean([rs_estimate(part) for part in parts])),
        # A clear no is a no. It does not matter that most photos give an even clearer one.
        "chi-square": chance if chance > _SMALLEST_REAL_CHANCE else 0.0,
    }


def responsible_detector(jpeg: JpegImage) -> int:
    """Return the quality of the detectors that fit an image best."""
    step = jpeg.luma_steps.mean()
    return min(MEAN_STEPS, key=lambda quality: abs(math.log(MEAN_STEPS[quality] / step)))


def _analyze_pixels(pixels: NDArray[np.uint8]) -> Report:
    scores = pixel_scores(pixels)

    def overwritten(share: float | None) -> str:
        if share is None:
            return "Cannot tell: there are too few smooth areas."
        return f"About {min(max(share, 0), 1):.0%} of the last bits look overwritten."

    even = scores["chi-square"] != 0
    return _report(
        "png",
        [
            _check("Weighted stego analysis", "png/weighted", scores["weighted"], overwritten),
            _check("RS analysis", "png/rs", scores["rs"], overwritten),
            _check(
                "Chi-square test",
                "png/chi-square",
                scores["chi-square"],
                lambda _: f"The last bits {'could all' if even else 'cannot all'} be random.",
            ),
        ],
    )


def _analyze_coefficients(jpeg: JpegImage) -> Report:
    if carries_robust_message(jpeg):
        finding = "This image holds a message from this program's robust mode."
        return Report(1, (Check("Robust mode", 1, finding),))
    name, detectors = f"jpeg/{responsible_detector(jpeg)}", load_detectors()
    histogram = TreeModel.load(detectors, f"{name}/histogram").score(histogram_features(jpeg))
    patterns = LinearModel.load(detectors, f"{name}/filter").score(filter_features(jpeg))
    return _report(
        name,
        [
            _check(
                "Value histogram",
                f"{name}/histogram/clean",
                histogram,
                lambda _: "Compares how often each coefficient occurs with what is natural.",
            ),
            _check(
                "Fine patterns",
                f"{name}/filter/clean",
                patterns,
                lambda _: "Looks for noise that does not belong to the picture.",
            ),
        ],
    )


def _check(
    name: str, clean: str, score: float | None, finding: Callable[[float | None], str]
) -> Check:
    suspicion = (
        None if score is None else CleanScores.load(load_detectors(), clean).suspicion(score)
    )
    return Check(name, suspicion, finding(score))


def _report(name: str, checks: list[Check]) -> Report:
    highest = max(check.suspicion for check in checks if check.suspicion is not None)
    # With several checks, it is more likely that one of them is high by chance.
    overall = CleanScores.load(load_detectors(), f"{name}/overall").suspicion(highest)
    return Report(overall, tuple(checks))
