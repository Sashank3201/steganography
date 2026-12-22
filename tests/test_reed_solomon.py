import pytest
from hypothesis import given
from hypothesis import strategies as st
from reedsolo import ReedSolomonError, RSCodec

from engine.ecc.reed_solomon import MAX_CODEWORD, UncorrectableError, correct, parity_bytes

# reedsolo is an independent implementation of the same code, so it can check every byte of ours.
parities = st.sampled_from([2, 8, 16, 32])


@st.composite
def damaged_codewords(
    draw: st.DrawFn, damage: tuple[float, float]
) -> tuple[bytes, bytes, int, int]:
    """Return (data, damaged codeword, parity size, number of wrong bytes)."""
    parity = draw(parities)
    data = draw(st.binary(min_size=1, max_size=MAX_CODEWORD - parity))
    codeword = bytearray(data + parity_bytes(data, parity))
    limit = parity // 2
    low, high = round(damage[0] * limit), min(round(damage[1] * limit), len(codeword))
    where = draw(st.sets(st.integers(0, len(codeword) - 1), min_size=low, max_size=high))
    for index in where:
        codeword[index] ^= draw(st.integers(1, 255))
    return data, bytes(codeword), parity, len(where)


@given(data=st.binary(min_size=1, max_size=200), parity=parities)
def test_parity_matches_the_library(data: bytes, parity: int) -> None:
    assert data + parity_bytes(data, parity) == bytes(RSCodec(parity).encode(data))


@given(damaged_codewords(damage=(0, 1)))
def test_errors_up_to_half_the_parity_are_corrected(case: tuple[bytes, bytes, int, int]) -> None:
    data, damaged, parity, _ = case

    assert correct(damaged, parity) == data


def test_every_position_can_be_corrected() -> None:
    data = bytes(range(MAX_CODEWORD - 2))
    codeword = data + parity_bytes(data, 2)

    for index in range(MAX_CODEWORD):
        damaged = bytearray(codeword)
        damaged[index] ^= 0x5A
        assert correct(bytes(damaged), 2) == data


@given(damaged_codewords(damage=(1.25, 3)))
def test_too_many_errors_never_return_the_wrong_length_or_crash(
    case: tuple[bytes, bytes, int, int],
) -> None:
    data, damaged, parity, _ = case

    try:
        result = correct(damaged, parity)
    except UncorrectableError:
        return
    # Rarely, a badly damaged codeword lands next to another valid one. That is unavoidable, but
    # what comes back must still be a real codeword.
    assert len(result) == len(data)
    wrong = sum(a != b for a, b in zip(result + parity_bytes(result, parity), damaged, strict=True))
    assert wrong <= parity // 2


def test_random_bytes_are_uncorrectable() -> None:
    with pytest.raises(UncorrectableError):
        correct(bytes(range(100, 200)), 32)


def test_library_agrees_that_this_cannot_be_repaired() -> None:
    # The search for the wrong bytes ends with a polynomial that has fewer roots than errors.
    damaged = bytes([0, 0, 1, 2, 4])

    with pytest.raises(ReedSolomonError):
        RSCodec(4).decode(damaged)
    with pytest.raises(UncorrectableError):
        correct(damaged, 4)
