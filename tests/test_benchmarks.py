import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

import benchmarks.__main__ as everything
from benchmarks import detection, robustness, tracing
from benchmarks.attacks import ATTACKS, crop, recompress
from benchmarks.train_detectors import QUALITY_RANGES
from benchmarks.training import fair_scores, train_linear, train_trees
from engine.carriers.jpeg_file import JpegImage
from engine.detect.analysis import responsible_detector
from engine.detect.models import LinearModel, TreeModel
from tests.jpegs import jpeg_bytes, scene


class RemembersPhotos(LinearModel):
    """A useless detector that gives 1 to every photo it was trained on."""

    def score(self, features: NDArray[Any]) -> float:
        return float(features[0] in self.weights)


def test_no_photo_is_judged_by_a_detector_that_has_seen_it() -> None:
    # The only feature is the photo's number. The second axis holds two versions of each photo.
    photos = np.arange(40.0).reshape(-1, 1, 1).repeat(2, axis=1)

    def train(clean: NDArray[Any], altered: NDArray[Any]) -> LinearModel:
        assert len(clean) == len(altered) == 60
        return RemembersPhotos(np.union1d(clean, altered), np.array(0))

    clean_scores, altered_scores = fair_scores(train, photos, photos)

    assert clean_scores.shape == altered_scores.shape == (40, 2)
    assert not clean_scores.any()
    assert not altered_scores.any()


@pytest.mark.parametrize("train", [train_trees, train_linear])
def test_detectors_learn_a_small_difference(train: Any) -> None:
    random = np.random.default_rng(0)
    clean = random.normal(0, 1, (200, 30))
    altered = random.normal(0, 1, (200, 30)) + np.where(np.arange(30) < 5, 0.8, 0)

    model: LinearModel | TreeModel = train(clean[:100], altered[:100])

    right = [
        model.score(b) > model.score(a) for a, b in zip(clean[100:], altered[100:], strict=True)
    ]
    assert np.mean(right) > 0.7  # Perfect knowledge of the five features would give 0.9.


@pytest.mark.parametrize("quality", range(65, 101))
def test_every_quality_is_judged_by_a_detector_that_has_learned_it(quality: int) -> None:
    jpeg = JpegImage.from_bytes(jpeg_bytes(scene(32, 32), quality))

    lowest, highest = QUALITY_RANGES[responsible_detector(jpeg)]

    assert lowest <= quality <= highest


def test_one_command_measures_everything_and_draws_the_charts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def synthetic_photos(first: int, count: int) -> list[Path]:
        paths = [tmp_path / f"{number}.jpg" for number in range(first, first + count)]
        for number, path in enumerate(paths):
            path.write_bytes(jpeg_bytes(scene(1024, 640, seed=number), 95))
        return paths

    monkeypatch.setattr(detection, "photos", synthetic_photos)
    monkeypatch.setattr(robustness, "photos", synthetic_photos)
    fewer = tuple(dataclasses.replace(m, sizes=m.sizes[3:5]) for m in detection.METHODS)
    monkeypatch.setattr(detection, "METHODS", fewer)
    monkeypatch.setattr(robustness, "ATTACKS", ATTACKS[:4])
    monkeypatch.setattr(tracing, "photos", lambda *_: synthetic_photos(0, 2))
    monkeypatch.setattr(tracing, "LEAKS", [recompress(75), crop(30)])
    monkeypatch.setattr(tracing, "BLENDS", (2,))
    monkeypatch.setattr(tracing, "CROWD", 50)
    monkeypatch.setattr(everything, "QUICK_LOOK", tmp_path / "quick look")
    monkeypatch.setattr(sys, "argv", ["benchmarks", "--photos", "8"])

    official = everything.RESULTS.read_bytes()

    everything.main()

    assert everything.RESULTS.read_bytes() == official
    results = json.loads((tmp_path / "quick look" / "results.json").read_text())
    assert results["detection"]["photos"] == results["robustness"]["photos"] == 8
    assert set(results["detection"]["methods"]) == {"PNG", "JPEG, plain", "JPEG, secret"}
    assert results["robustness"]["attacks"]["JPEG quality 75"]["robust"] == 1
    charts = sorted(path.name for path in (tmp_path / "quick look").glob("*.svg"))
    assert charts == ["detection.svg", "quality.svg", "robustness.svg"]
    assert (tmp_path / "quick look" / "marks.png").exists()
    assert results["tracing"]["wrongly named"] == 0
    assert results["tracing"]["innocent"]["highest"] < 5
    printed = capsys.readouterr().out
    assert "| JPEG quality 75 | 100% | 100% | 0% |" in printed
    assert "| Crop by 30% | 100% | 100% |" in printed
