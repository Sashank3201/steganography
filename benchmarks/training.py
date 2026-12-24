"""Train detectors with scikit-learn, and turn them into the engine's own model classes."""

from collections.abc import Callable
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sklearn.ensemble import GradientBoostingClassifier

from engine.detect.models import LinearModel, TreeModel

Features = NDArray[Any]
"""One row per picture."""

Trainer = Callable[[Features, Features], LinearModel | TreeModel]
"""Learns to tell clean pictures (first) from altered ones (second)."""


def train_trees(clean: Features, altered: Features) -> TreeModel:
    """Gradient boosting: each small tree corrects the mistakes of all trees before it."""
    pictures = np.concatenate([clean, altered]).astype(np.float32)
    labels = np.repeat([0, 1], [len(clean), len(altered)])
    boosting = GradientBoostingClassifier(
        n_estimators=200, max_depth=3, subsample=0.5, max_features="sqrt", random_state=0
    ).fit(pictures, labels)

    trees = [stage[0].tree_ for stage in boosting.estimators_]
    shape = len(trees), max(tree.node_count for tree in trees)
    features, thresholds, values = np.zeros(shape, np.int16), np.zeros(shape), np.zeros(shape)
    children = np.zeros((*shape, 2), np.int8)
    for number, tree in enumerate(trees):
        count = tree.node_count
        leaf = tree.children_left < 0
        itself = np.arange(count)
        features[number, :count] = np.where(leaf, 0, tree.feature)
        thresholds[number, :count] = np.where(leaf, 0, tree.threshold)
        children[number, :count, 0] = np.where(leaf, itself, tree.children_left)
        children[number, :count, 1] = np.where(leaf, itself, tree.children_right)
        values[number, :count] = boosting.learning_rate * tree.value[:, 0, 0]

    model = TreeModel(features, thresholds, children, values)
    expected = boosting.decision_function(pictures[:20])
    if not np.allclose([model.score(picture) for picture in pictures[:20]], expected):
        raise AssertionError("The converted trees do not give the same scores.")
    return model


def train_linear(clean: Features, altered: Features) -> LinearModel:
    """Ridge regression: find one weight per feature, and keep all of them small."""
    pictures = np.concatenate([clean, altered]).astype(np.float64)
    wanted = np.repeat([-1.0, 1.0], [len(clean), len(altered)])
    mean, spread = pictures.mean(axis=0), pictures.std(axis=0) + 1e-7
    scaled = (pictures - mean) / spread
    # There are more features than pictures, so it is faster to compare the pictures.
    similarity = scaled @ scaled.T
    similarity[np.diag_indices_from(similarity)] += 0.01 * np.trace(similarity) / len(similarity)
    weights = scaled.T @ np.linalg.solve(similarity, wanted) / spread
    return LinearModel(weights.astype(np.float32), np.array(-mean @ weights))


def fair_scores(
    train: Trainer, clean: Features, altered: Features, folds: int = 4
) -> tuple[Features, Features]:
    """Score every picture with a detector that has never seen it.

    Rows with the same number come from the same photo, and always stay together. If a detector
    were tested on the altered version of a photo it was trained on, it could recognise the photo
    instead of the hidden data. Inputs may have a second axis for several versions of each photo.
    """
    fold = np.arange(len(clean)) % folds
    results = np.zeros(clean.shape[:-1]), np.zeros(altered.shape[:-1])
    for current in range(folds):
        seen, unseen = fold != current, fold == current
        model = train(*(kind[seen].reshape(-1, kind.shape[-1]) for kind in (clean, altered)))
        for result, kind in zip(results, (clean, altered), strict=True):
            scores = [model.score(picture) for picture in kind[unseen].reshape(-1, kind.shape[-1])]
            result[unseen] = np.reshape(scores, result[unseen].shape)
    return results
