from collections.abc import Callable

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from numpy.typing import NDArray

from engine.detect.statistics import (
    chance_of_even_pairs,
    chi_square_chance,
    rs_estimate,
    weighted_stego_estimate,
)
from tests.jpegs import document, scene

Estimator = Callable[[NDArray[np.uint8]], float]


def weighted_share(pixels: NDArray[np.uint8]) -> float:
    return weighted_stego_estimate(pixels).share


estimators = pytest.mark.parametrize("estimate", [rs_estimate, weighted_share])


def photo() -> NDArray[np.uint8]:
    return np.asarray(scene(640, 480))


def with_hidden_bits(pixels: NDArray[np.uint8], share: float) -> NDArray[np.uint8]:
    """Replace the last bit of this share of all values, chosen at random, with a random bit."""
    random = np.random.default_rng(1)
    chosen = random.random(pixels.shape) < share
    bits = random.integers(0, 2, pixels.shape, dtype=np.uint8)
    return np.where(chosen, pixels & 0xFE | bits, pixels)


@pytest.mark.parametrize(
    ("statistic", "degrees", "chance"),
    [(124.342, 100, 0.05), (77.929, 100, 0.95), (18.307, 10, 0.05), (149.449, 100, 0.001)],
)
def test_chi_square_chance_matches_published_tables(
    statistic: float, degrees: int, chance: float
) -> None:
    assert chi_square_chance(statistic, degrees) == pytest.approx(chance, rel=0.02)


def test_even_pairs_are_what_a_full_image_looks_like() -> None:
    assert chance_of_even_pairs(photo()) < 1e-6
    assert chance_of_even_pairs(with_hidden_bits(photo(), 0.3)) < 1e-6
    assert chance_of_even_pairs(with_hidden_bits(photo(), 1.0)) > 0.001


@estimators
@pytest.mark.parametrize("share", [0, 0.05, 0.2, 0.5, 0.9])
def test_estimates_are_close_to_the_truth(estimate: Estimator, share: float) -> None:
    # The evenly coloured shapes in the test picture push the estimates up a little.
    assert estimate(with_hidden_bits(photo(), share)) == pytest.approx(share, abs=0.07)


def test_weighted_stego_still_works_when_every_pixel_is_used() -> None:
    assert weighted_share(with_hidden_bits(photo(), 1)) == pytest.approx(1, abs=0.05)


def test_weighted_stego_knows_when_it_cannot_tell() -> None:
    # On a page, nearly every pixel is pure white or black, and the rest are edges of letters.
    page = np.asarray(document())

    assert weighted_stego_estimate(photo()).margin < 0.05
    assert weighted_stego_estimate(page).margin > 1


@estimators
@pytest.mark.parametrize(
    "pixels",
    [
        np.zeros((40, 40), np.uint8),
        np.full((40, 40), 255, np.uint8),
        np.zeros((1, 1), np.uint8),
        np.zeros((3, 500), np.uint8),
        np.tile(np.array([[0, 255]], np.uint8), (40, 20)),
        # Here the equation of the RS analysis is not quadratic, or has no solution at all.
        np.array([[3, 1, 0, 2], [2, 1, 2, 1], [1, 2, 0, 0], [3, 0, 2, 3]], np.uint8),
        np.array([[2, 1, 3, 3], [2, 1, 0, 2], [2, 1, 0, 2], [2, 3, 2, 3]], np.uint8),
    ],
    ids=["black", "white", "one pixel", "thin", "stripes", "linear", "unsolvable"],
)
def test_unusual_images_give_a_number(estimate: Estimator, pixels: NDArray[np.uint8]) -> None:
    assert np.isfinite(estimate(pixels))


@given(st.binary(min_size=1, max_size=300))
def test_chance_of_even_pairs_is_always_a_chance(data: bytes) -> None:
    assert 0 <= chance_of_even_pairs(np.frombuffer(data, np.uint8)) <= 1
