from pathlib import Path

import numpy as np
import pytest

from engine.detect.models import (
    CleanScores,
    LinearModel,
    TreeModel,
    load_arrays,
    save_arrays,
)

# One tree: is feature 0 above 5? If so, is feature 2 above 1?   Leaves: -1, 2 and 7.
TREE = TreeModel(
    features=np.array([[0, 0, 2, 0, 0]]),
    thresholds=np.array([[5.0, 0, 1, 0, 0]]),
    children=np.array([[[1, 2], [1, 1], [3, 4], [3, 3], [4, 4]]]),
    values=np.array([[0.0, -1, 0, 2, 7]]),
)


def test_linear_model_adds_up_weighted_features() -> None:
    model = LinearModel(weights=np.array([1.0, -2.0]), offset=np.array(0.5))

    assert model.score(np.array([3.0, 1.0])) == 1.5


@pytest.mark.parametrize(("features", "score"), [([5, 9, 9], -1), ([6, 0, 1], 2), ([6, 0, 1.5], 7)])
def test_tree_model_follows_the_branches(features: list[float], score: float) -> None:
    assert TREE.score(np.array(features)) == score


def test_tree_model_adds_up_all_trees() -> None:
    twice = TreeModel(
        features=np.concatenate([TREE.features, TREE.features]),
        thresholds=np.concatenate([TREE.thresholds, TREE.thresholds]),
        children=np.concatenate([TREE.children, TREE.children]),
        values=np.concatenate([TREE.values, 10 * TREE.values]),
    )

    assert twice.score(np.array([6.0, 0, 2])) == 77


def test_suspicion_is_the_share_of_clean_photos_that_look_less_suspicious() -> None:
    clean = CleanScores(np.array([1.0, 2, 3, 4]))

    assert clean.suspicion(0.5) == 0
    assert clean.suspicion(2.5) == pytest.approx(2 / 5)
    assert clean.suspicion(4) == pytest.approx(3 / 5)


def test_suspicion_never_claims_certainty() -> None:
    # Nothing is known about scores that no clean photo has reached.
    assert CleanScores(np.arange(99.0)).suspicion(1e9) == 0.99


def test_models_survive_saving(tmp_path: Path) -> None:
    linear = LinearModel(weights=np.array([1.0, -2.0]), offset=np.array(0.5))
    path = tmp_path / "models.npz"

    save_arrays(path, {"a": linear, "b/trees": TREE, "clean": CleanScores(np.array([1.0, 2]))})
    arrays = load_arrays(path)

    assert LinearModel.load(arrays, "a").score(np.array([3.0, 1.0])) == 1.5
    assert TreeModel.load(arrays, "b/trees").score(np.array([6.0, 0, 2])) == 7
    assert CleanScores.load(arrays, "clean").suspicion(1.5) == pytest.approx(1 / 3)


def test_files_with_python_objects_are_refused(tmp_path: Path) -> None:
    # Loading pickled objects can run any code that the file's author put there.
    path = tmp_path / "models.npz"
    np.savez(path, trap=np.array([{"any": "object"}]))

    with pytest.raises(ValueError, match="pickle"):
        load_arrays(path)
