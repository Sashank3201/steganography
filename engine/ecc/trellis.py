"""Hide bits by changing as few places as possible, and only where it is least noticeable.

The receiver combines the bits of many slots, in a pattern both sides know, and gets the message.
A huge number of different slot contents give the same message, so the sender can pick the one that
is cheapest to reach. The receiver does not need to know which slots were changed, or why.

The pattern is a syndrome-trellis code (Filler, Judas and Fridrich, 2011). Every message bit has a
group of slots, and each slot influences up to ROWS message bits: its own and the ones after it.
Finding the cheapest content is a shortest-path problem. Walk through the slots one by one, and
for each of the 256 possible states of the next 8 message bits remember the cheapest way to get
there. At the end, follow the best path back to the start.
"""

from math import gcd
from typing import Any

import numpy as np
from numpy.typing import NDArray

# Changing any of these makes existing messages unreadable.
ROWS = 8
MAX_WIDTH = 32
_SEGMENT_BITS = 256

# Which of the next 8 message bits a slot influences, for each slot of a group. Every column has
# its first and last bit set. This order wasted the least out of 40 random ones.
# fmt: off
_COLUMNS = np.array([
    221, 183, 185, 179, 243, 217, 229, 233, 237, 141, 215, 195, 175, 225, 227, 157,
    235, 241, 205, 137, 143, 139, 223, 165, 207, 249, 197, 153, 209, 135, 147, 181,
])
# fmt: on

_STATES = np.arange(1 << ROWS)
_SEGMENTS_AT_ONCE = 64  # Limits memory; has no influence on the result.


def _layout(count: int) -> tuple[int, int]:
    """Split message bits into independent segments of equal length, so they can run in parallel."""
    segments = -(-count // _SEGMENT_BITS)
    return segments, -(-count // segments)


def _spread(count: int) -> NDArray[np.int64]:
    """Return an order that jumps evenly back and forth across all slots.

    A message bit can only choose among slots that come close together. In reading order, those
    would all lie in the same part of the picture, and some bits would be forced into empty sky.
    """
    jump = count * 618 // 1000
    while gcd(jump, count) != 1:
        jump += 1
    return np.arange(count) * jump % count


def slots_for(count: int, free: int) -> int:
    """Return how many of the free slots to use for `count` bits. More slots mean more choice."""
    segments, length = _layout(count)
    return min(MAX_WIDTH, free // (segments * length)) * segments * length


def hide(
    values: NDArray[np.uint8], costs: NDArray[Any], bits: NDArray[np.uint8]
) -> NDArray[np.uint8]:
    """Return the cheapest new slot values from which reveal() reads these bits."""
    segments, length = _layout(len(bits))
    padded = np.zeros(segments * length, dtype=np.uint8)
    padded[: len(bits)] = bits
    message = padded.reshape(segments, length)

    order = _spread(len(values))
    old = values[order].reshape(segments, -1)
    prices = costs[order].reshape(segments, -1).astype(np.float32)
    new = [
        _cheapest_path(old[part], prices[part], message[part])
        for start in range(0, segments, _SEGMENTS_AT_ONCE)
        for part in [slice(start, start + _SEGMENTS_AT_ONCE)]
    ]
    result = np.empty_like(values)
    result[order] = np.concatenate(new).reshape(-1)
    return result


def reveal(values: NDArray[np.uint8], count: int) -> NDArray[np.uint8]:
    """Read `count` message bits back from the slot values."""
    segments, length = _layout(count)
    groups = values[_spread(len(values))].reshape(segments, length, -1)
    columns = _COLUMNS[: groups.shape[2]]
    message = np.zeros((segments, length + ROWS), dtype=np.uint8)
    for row in range(ROWS):
        influences = (columns >> row & 1).astype(np.uint8)
        message[:, row : row + length] ^= np.bitwise_xor.reduce(groups * influences, axis=2)
    return message[:, :length].reshape(-1)[:count]


def _cheapest_path(
    values: NDArray[np.uint8], costs: NDArray[np.float32], message: NDArray[np.uint8]
) -> NDArray[np.uint8]:
    """Solve several segments side by side. Rows are segments; the message has one bit per group."""
    segments, slots = values.shape
    length = message.shape[1]
    width = slots // length
    each = np.arange(segments)
    price_of_zero = np.where(values == 1, costs, np.float32(0))[:, :, None]
    price_of_one = np.where(values == 0, costs, np.float32(0))[:, :, None]

    def columns(bit: int) -> NDArray[np.int64]:
        # Near the end there are fewer than 8 message bits left to influence.
        remaining: NDArray[np.int64] = _COLUMNS[:width] & ((1 << min(ROWS, length - bit)) - 1)
        return remaining

    # Bit k of a state says what message bit number (current + k) would be so far.
    totals = np.full((segments, len(_STATES)), np.inf, dtype=np.float32)
    totals[:, 0] = 0
    took_one = np.empty((slots, segments, len(_STATES) // 8), dtype=np.uint8)
    # This loop runs once per slot, so it reuses its arrays: nearly three times as fast.
    with_zero, with_one = np.empty_like(totals), np.empty_like(totals)
    for bit in range(length):
        for slot, column in enumerate(columns(bit), start=bit * width):
            np.add(totals, price_of_zero[:, slot], out=with_zero)
            np.take(totals, _STATES ^ column, axis=1, out=with_one, mode="clip")
            with_one += price_of_one[:, slot]
            took_one[slot] = np.packbits(with_one < with_zero, axis=1)
            np.minimum(with_one, with_zero, out=totals)
        # This message bit is final now. Keep the states that have it right, and move on.
        totals[:, : len(_STATES) // 2] = totals.reshape(segments, -1, 2)[each, :, message[:, bit]]
        totals[:, len(_STATES) // 2 :] = np.inf

    result = np.empty_like(values)
    state = np.zeros(segments, dtype=np.int64)
    for bit in reversed(range(length)):
        state = 2 * state + message[:, bit]
        for index, column in reversed(list(enumerate(columns(bit)))):
            slot = bit * width + index
            chosen = took_one[slot][each, state >> 3] >> (7 - (state & 7)) & 1
            result[:, slot] = chosen
            state ^= chosen * column
    return result
