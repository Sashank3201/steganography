"""What all carriers have in common."""

from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from engine.errors import CarrierError

MAX_PIXELS = 50_000_000
TOO_LARGE = f"This image is too large. The limit is {MAX_PIXELS:,} pixels."


class Carrier(Protocol):
    """A decoded image with numbered places, called slots, that can each hold one bit."""

    n_slots: int

    def read(self, slots: NDArray[np.int64]) -> NDArray[Any]:
        """Return what each slot holds, from 0 (certainly a 0) to 1 (certainly a 1)."""

    def write(self, slots: NDArray[np.int64], bits: NDArray[np.uint8]) -> None:
        """Store one bit in each slot."""

    def to_bytes(self) -> bytes:
        """Encode the image without losing any hidden bit."""


def check_size(width: int, height: int) -> None:
    """Refuse images that would exhaust memory. Call this before decoding them."""
    if width * height > MAX_PIXELS:
        raise CarrierError(TOO_LARGE)
