"""What all carriers have in common."""

from abc import ABC, abstractmethod
from typing import Any

import numpy as np
from numpy.typing import NDArray

from engine.errors import CarrierError

MAX_PIXELS = 50_000_000
TOO_LARGE = f"This image is too large. The limit is {MAX_PIXELS:,} pixels."


class Carrier(ABC):
    """A decoded image with numbered places, called slots, that can each hold one bit."""

    n_slots: int

    @abstractmethod
    def read(self, slots: NDArray[np.int64]) -> NDArray[Any]:
        """Return what each slot holds, from 0 (certainly a 0) to 1 (certainly a 1)."""

    @abstractmethod
    def write(self, slots: NDArray[np.int64], bits: NDArray[np.uint8]) -> None:
        """Store one bit in each slot."""

    @abstractmethod
    def to_bytes(self) -> bytes:
        """Encode the image without losing any hidden bit."""

    def costs(self, slots: NDArray[np.int64]) -> NDArray[np.float32]:
        """Return how much changing each slot would give away. By default, all are equal."""
        return np.broadcast_to(np.float32(1), len(slots))

    @property
    def budget(self) -> int:
        """The most bits that should be hidden in this image. By default, one per slot."""
        return self.n_slots


def check_size(width: int, height: int) -> None:
    """Refuse images that would exhaust memory. Call this before decoding them."""
    if width * height > MAX_PIXELS:
        raise CarrierError(TOO_LARGE)
