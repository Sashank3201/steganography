import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from engine.ecc.coding import MAX_REPEATS, MIN_REPEATS, Coding, PlainCoding, RobustCoding
from engine.ecc.reed_solomon import UncorrectableError
from engine.payload import bytes_to_bits

codings = st.sampled_from([PlainCoding(), RobustCoding()])


@settings(deadline=None)
@given(coding=codings, data=st.binary(min_size=1, max_size=600), spare=st.integers(0, 20_000))
def test_undamaged_data_comes_back(coding: Coding, data: bytes, spare: int) -> None:
    free = 8 * len(data) + spare
    if len(data) > coding.largest(free):
        return
    count = coding.slots_for(len(data), free)

    values = coding.encode(data, count)

    assert len(values) == count <= free
    assert coding.decode(values, len(data)) == data


@given(free=st.integers(0, 50_000))
def test_largest_robust_size_leaves_room_for_the_minimum_repeats(free: int) -> None:
    coding = RobustCoding()

    def one_copy(size: int) -> int:
        return coding.slots_for(size, 10**6) // MAX_REPEATS

    largest = coding.largest(free)

    assert largest == 0 or MIN_REPEATS * one_copy(largest) <= free
    assert MIN_REPEATS * one_copy(largest + 1) > free


def test_repeats_stop_at_the_maximum() -> None:
    coding = RobustCoding()

    assert coding.slots_for(16, 10**6) == 8 * (16 + 32) * MAX_REPEATS


def test_robust_coding_survives_a_tenth_of_all_bits_flipped() -> None:
    # Voting over five copies leaves about 6 of these 92 bytes wrong; 16 can be repaired.
    coding, data = RobustCoding(), bytes(range(60))
    values = coding.encode(data, coding.slots_for(60, 10**6))
    flipped = np.random.default_rng(1).random(len(values)) < 0.1

    assert coding.decode(np.abs(values - flipped.astype(float)), 60) == data


def test_confident_copies_outvote_uncertain_ones() -> None:
    coding, data = RobustCoding(), b"a secret of 24 bytes ..."
    right = coding.encode(data, coding.slots_for(24, 10**6)).reshape(MAX_REPEATS, -1)
    # Three of five copies lean slightly the wrong way; a plain majority vote would lose.
    votes = [right[0], right[1], *[np.abs(right[0] - 0.55)] * 3]

    assert coding.decode(np.concatenate(votes), 24) == data


def test_a_damaged_area_is_spread_over_all_codewords() -> None:
    coding, data = RobustCoding(), bytes(range(256)) * 2
    count = len(coding.encode(data, coding.slots_for(512, 10**6))) // MAX_REPEATS
    values = coding.encode(data, count).copy()
    # 40 bytes in a row is more than one codeword can repair, but these 512 bytes fill three.
    values[8 * 100 : 8 * 140] ^= 1

    assert coding.decode(values, 512) == data


def test_hopeless_damage_is_reported() -> None:
    coding = RobustCoding()
    count = coding.slots_for(60, 10**6)

    with pytest.raises(UncorrectableError):
        coding.decode(np.random.default_rng(1).random(count), 60)


def test_plain_coding_uses_one_slot_per_bit() -> None:
    coding = PlainCoding()

    assert coding.slots_for(5, 10**6) == 40
    assert coding.largest(47) == 5
    assert np.array_equal(coding.encode(b"hello", 40), bytes_to_bits(b"hello"))
