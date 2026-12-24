import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.typing import NDArray

from engine.ecc.trellis import MAX_WIDTH, hide, reveal, slots_for


def random_case(
    bits: int, width: int, seed: int = 0
) -> tuple[NDArray[np.uint8], NDArray[np.float32], NDArray[np.uint8]]:
    """Return slot values, the cost of changing each, and a message."""
    random = np.random.default_rng(seed)
    count = slots_for(bits, bits * width)
    values = random.integers(0, 2, count, dtype=np.uint8)
    costs = np.exp(random.normal(0, 1.5, count)).astype(np.float32)
    return values, costs, random.integers(0, 2, bits, dtype=np.uint8)


def total_cost(
    before: NDArray[np.uint8], after: NDArray[np.uint8], costs: NDArray[np.float32]
) -> float:
    return float(costs[before != after].sum())


@settings(deadline=None, max_examples=50)
@given(bits=st.integers(1, 700), free=st.integers(1_400, 30_000), seed=st.integers(0, 1000))
def test_message_comes_back(bits: int, free: int, seed: int) -> None:
    random = np.random.default_rng(seed)
    count = slots_for(bits, free)
    values = random.integers(0, 2, count, dtype=np.uint8)
    message = random.integers(0, 2, bits, dtype=np.uint8)

    changed = hide(values, random.random(count, np.float32), message)

    assert np.array_equal(reveal(changed, bits), message)


@pytest.mark.parametrize("seed", range(5))
def test_no_other_choice_would_be_cheaper(seed: int) -> None:
    random = np.random.default_rng(seed)
    values = random.integers(0, 2, 12, dtype=np.uint8)
    costs = random.random(12, np.float32)
    message = random.integers(0, 2, 4, dtype=np.uint8)

    every_content = np.arange(2**12)[:, None] >> np.arange(12) & 1
    cheapest = min(
        total_cost(values, content, costs)
        for content in every_content.astype(np.uint8)
        if np.array_equal(reveal(content, 4), message)
    )

    assert total_cost(values, hide(values, costs, message), costs) == pytest.approx(cheapest)


def test_nothing_changes_if_the_message_is_already_there() -> None:
    values, costs, _ = random_case(bits=300, width=8)

    assert np.array_equal(hide(values, costs, reveal(values, 300)), values)


@pytest.mark.parametrize("width", [5, 13, MAX_WIDTH])
def test_cost_is_close_to_the_theoretical_minimum(width: int) -> None:
    bits = 2048
    values, costs, message = random_case(bits, width)

    spent = total_cost(values, hide(values, costs, message), costs)

    assert spent < 1.25 * smallest_possible_cost(costs, bits)


def smallest_possible_cost(costs: NDArray[np.float32], bits: int) -> float:
    """What a perfect code would spend: change each slot with a probability that fits its cost."""
    low, high = 0.0, 1000.0
    for _ in range(60):
        strength = (low + high) / 2
        chance = 1 / (1 + np.exp(np.minimum(strength * costs.astype(float), 500)))
        information = -(chance * np.log2(chance) + (1 - chance) * np.log2(1 - chance)).sum()
        low, high = (strength, high) if information > bits else (low, strength)
    return float((chance * costs).sum())


def test_expensive_places_are_avoided_even_when_they_come_in_a_row() -> None:
    # Like a photo whose upper half is empty sky.
    values, _, message = random_case(bits=512, width=16)
    costs = np.ones(len(values), dtype=np.float32)
    costs[: len(values) // 2] = 1e6

    changed = hide(values, costs, message) != values

    assert changed.any()
    assert not changed[: len(values) // 2].any()


def test_message_survives_even_if_every_place_is_expensive() -> None:
    values, _, message = random_case(bits=512, width=16)

    changed = hide(values, np.full(len(values), 1e9, dtype=np.float32), message)

    assert np.array_equal(reveal(changed, 512), message)


def test_slots_per_bit_grow_with_the_space_up_to_a_limit() -> None:
    assert slots_for(256, 256 * 10 + 5) == 2560
    assert slots_for(256, 10**9) == 256 * MAX_WIDTH
    assert slots_for(256, 255) == 0
