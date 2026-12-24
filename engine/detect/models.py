"""Apply trained detectors.

Training needs scikit-learn and happens in benchmarks/train_detectors.py. Using the result takes
only a few lines of NumPy, and the models are stored as plain numbers. Unlike the usual pickle
files, those cannot contain code, and they do not depend on the version that wrote them.
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Self

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True)
class Stored:
    """A group of arrays with a common name in the file."""

    @classmethod
    def load(cls, arrays: Mapping[str, NDArray[Any]], name: str) -> Self:
        return cls(**{field.name: arrays[f"{name}/{field.name}"] for field in fields(cls)})


@dataclass(frozen=True)
class LinearModel(Stored):
    """Every feature counts for or against, with its own weight."""

    weights: NDArray[Any]
    offset: NDArray[Any]

    def score(self, features: NDArray[Any]) -> float:
        return float(features @ self.weights + self.offset)


@dataclass(frozen=True)
class TreeModel(Stored):
    """Many small decision trees whose answers are added up (gradient boosting).

    All arrays start with (tree, node). A leaf's children are the leaf itself.
    """

    features: NDArray[Any]
    thresholds: NDArray[Any]
    children: NDArray[Any]
    values: NDArray[Any]

    def score(self, features: NDArray[Any]) -> float:
        trees = np.arange(len(self.features))
        nodes = np.zeros(len(self.features), dtype=np.int64)
        while True:
            above = features[self.features[trees, nodes]] > self.thresholds[trees, nodes]
            following = self.children[trees, nodes, above.astype(np.int64)]
            if np.array_equal(following, nodes):
                return float(self.values[trees, nodes].sum())
            nodes = following


@dataclass(frozen=True)
class CleanScores(Stored):
    """The scores of clean photos, in ascending order, to compare others with."""

    scores: NDArray[Any]

    def suspicion(self, score: float) -> float:
        """Return the share of clean photos that look less suspicious."""
        return float(np.searchsorted(self.scores, score)) / (len(self.scores) + 1)


def load_arrays(path: Path) -> dict[str, NDArray[Any]]:
    with np.load(path, allow_pickle=False) as file:
        return dict(file)


def save_arrays(path: Path, groups: Mapping[str, Stored]) -> None:
    arrays = {
        f"{name}/{field.name}": getattr(group, field.name)
        for name, group in groups.items()
        for field in fields(group)
    }
    np.savez_compressed(path, allow_pickle=False, **arrays)
