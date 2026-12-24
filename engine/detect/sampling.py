"""Judge large pictures by a few parts of them.

The detectors have learned from small photos, so looking at every pixel of a large one would not
make their judgement any better. It would only take more time and memory, and because a tiny file
can unfold into a giant picture, an attacker could use that to bring a server down.
"""

import numpy as np
from numpy.typing import NDArray

_COUNT = 4


def windows[Kind: np.generic](values: NDArray[Kind], size: int) -> list[NDArray[Kind]]:
    """Return four windows of this many cells each, evenly spread along the longer side.

    The first two axes are the rows and columns of the picture. A small picture is returned as a
    whole.
    """
    if values.shape[0] * values.shape[1] <= _COUNT * size:
        return [values]
    axis = int(values.shape[1] > values.shape[0])
    length = size // values.shape[1 - axis]
    starts = np.linspace(0, values.shape[axis] - length, _COUNT).astype(int)
    if axis == 0:
        return [values[start : start + length] for start in starts]
    return [values[:, start : start + length] for start in starts]
