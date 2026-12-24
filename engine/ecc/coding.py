"""How bytes are turned into bits for a carrier, with or without protection against damage."""

from itertools import chain
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from engine.ecc import trellis
from engine.ecc.reed_solomon import MAX_CODEWORD, correct, parity_bytes
from engine.payload import bits_to_bytes, bytes_to_bits

PARITY = 32
MIN_REPEATS = 3
MAX_REPEATS = 5

_DATA_PER_CODEWORD = MAX_CODEWORD - PARITY


class Coding(Protocol):
    """Turns bytes into one bit per slot and back.

    Values read back from slots range from 0 (certainly a 0) to 1 (certainly a 1).
    """

    def slots_for(self, size: int, free: int) -> int:
        """Return how many of the free slots to use for `size` bytes."""

    def largest(self, free: int) -> int:
        """Return the most bytes that can be stored in this many slots."""

    def encode(
        self, data: bytes, current: NDArray[Any], costs: NDArray[np.float32]
    ) -> NDArray[np.uint8]:
        """Return the bits to put in the slots, given what they hold and what changes cost."""

    def decode(self, values: NDArray[Any], size: int) -> bytes:
        """Recover `size` bytes, or raise UncorrectableError."""


class PlainCoding:
    """One slot per bit, for images that reach the receiver unchanged."""

    def slots_for(self, size: int, free: int) -> int:
        return 8 * size

    def largest(self, free: int) -> int:
        return free // 8

    def encode(
        self, data: bytes, current: NDArray[Any], costs: NDArray[np.float32]
    ) -> NDArray[np.uint8]:
        return bytes_to_bits(data)

    def decode(self, values: NDArray[Any], size: int) -> bytes:
        return bits_to_bytes(values)


class SyndromeCoding:
    """Many slots per bit, of which the sender changes as few and as harmless ones as possible.

    Like PlainCoding, this needs an image that reaches the receiver unchanged.
    """

    def slots_for(self, size: int, free: int) -> int:
        return trellis.slots_for(8 * size, free)

    def largest(self, free: int) -> int:
        return free // 16  # With fewer than two slots per bit, there would be nothing to choose.

    def encode(
        self, data: bytes, current: NDArray[Any], costs: NDArray[np.float32]
    ) -> NDArray[np.uint8]:
        return trellis.hide(current, costs, bytes_to_bits(data))

    def decode(self, values: NDArray[Any], size: int) -> bytes:
        return bits_to_bytes(trellis.reveal(values, 8 * size))


class RobustCoding:
    """Reed-Solomon codewords, interleaved, with the whole result repeated up to MAX_REPEATS times.

    Slots are handed out from the top of the image to the bottom, so each copy lands in a
    different part of the picture.
    """

    def slots_for(self, size: int, free: int) -> int:
        one_copy = 8 * _protected_size(size)
        return min(MAX_REPEATS, free // one_copy) * one_copy

    def largest(self, free: int) -> int:
        full_codewords, rest = divmod(free // (8 * MIN_REPEATS), MAX_CODEWORD)
        return full_codewords * _DATA_PER_CODEWORD + max(0, rest - PARITY)

    def encode(
        self, data: bytes, current: NDArray[Any], costs: NDArray[np.float32]
    ) -> NDArray[np.uint8]:
        one_copy = bytes_to_bits(_protect(data))
        return np.tile(one_copy, len(current) // len(one_copy))

    def decode(self, values: NDArray[Any], size: int) -> bytes:
        # Averaging lets a few clear copies outvote several doubtful ones.
        average = values.reshape(-1, 8 * _protected_size(size)).mean(axis=0)
        return _repair(bits_to_bytes((average > 0.5).astype(np.uint8)), size)


def _codewords(size: int) -> int:
    return -(-size // _DATA_PER_CODEWORD)


def _protected_size(size: int) -> int:
    return size + PARITY * _codewords(size)


def _protect(data: bytes) -> bytes:
    """Append parity. Codeword i of n covers every n-th byte, starting at i.

    Neighbouring bytes therefore belong to different codewords, so a damaged area costs each
    codeword a few bytes instead of destroying one completely.
    """
    n = _codewords(len(data))
    parities = [parity_bytes(data[i::n], PARITY) for i in range(n)]
    return data + bytes(chain.from_iterable(zip(*parities, strict=True)))


def _repair(protected: bytes, size: int) -> bytes:
    n = _codewords(size)
    data, parities = bytearray(protected[:size]), protected[size:]
    for i in range(n):
        data[i::n] = correct(bytes(data[i::n]) + parities[i::n], PARITY)
    return bytes(data)
