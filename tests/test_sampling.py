import tracemalloc

import numpy as np
import pytest

from engine.carriers.jpeg_file import JpegImage
from engine.detect.analysis import pixel_scores
from engine.detect.features import filter_features, histogram_features
from engine.detect.sampling import windows
from tests.jpegs import jpeg_bytes, landscape


@pytest.mark.parametrize(
    "shape", [(4000, 3000, 3), (3000, 4000, 1), (100, 90_000, 3), (90_000, 100)]
)
def test_large_pictures_are_cut_down_to_spread_out_windows(shape: tuple[int, ...]) -> None:
    long_axis = int(np.argmax(shape))
    place = np.arange(shape[long_axis]).reshape(-1 if long_axis == 0 else (1, -1))
    values = np.broadcast_to(place.reshape(-1, *[1] * (len(shape) - 1 - long_axis)), shape)

    parts = windows(values, 1_000_000)

    assert len(parts) == 4
    starts = [int(part.min()) for part in parts]
    assert starts[0] == 0
    assert parts[-1].max() == shape[long_axis] - 1
    assert np.ptp(np.diff(starts)) <= 1
    for part in parts:
        assert part.shape[1 - long_axis] == shape[1 - long_axis]
        assert 0.9e6 <= part.shape[0] * part.shape[1] <= 1e6


def test_small_pictures_are_used_as_they_are() -> None:
    values = np.zeros((2000, 2000, 3))

    (only,) = windows(values, 1_000_000)

    assert only is values


def test_huge_pictures_need_no_more_memory_than_large_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tiny file can unfold into 50 megapixels. Analyzing those once took more than 15 GB."""
    monkeypatch.setattr("engine.detect.analysis._WINDOW", 60_000)
    monkeypatch.setattr("engine.detect.features._WINDOW", 60_000 // 64)

    def needed(width: int, height: int) -> int:
        picture = landscape(width, height)
        pixels, jpeg = np.asarray(picture), JpegImage.from_bytes(jpeg_bytes(picture))
        tracemalloc.start()
        pixel_scores(pixels)
        histogram_features(jpeg)
        filter_features(jpeg)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        return peak

    assert needed(1600, 1200) < 1.5 * needed(480, 480)


def test_windows_look_like_the_whole_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    picture = landscape(900, 700)
    jpeg = JpegImage.from_bytes(jpeg_bytes(picture))
    random = np.random.default_rng(0)
    pixels = np.asarray(picture)
    hidden = pixels & 0xFE | random.integers(0, 2, pixels.shape)
    pixels = np.where(random.random(pixels.shape) < 0.3, hidden, pixels).astype(np.uint8)

    def judge() -> tuple[np.ndarray, np.ndarray, dict[str, float | None]]:
        return histogram_features(jpeg), filter_features(jpeg), pixel_scores(pixels)

    whole = judge()
    monkeypatch.setattr("engine.detect.analysis._WINDOW", 60_000)
    monkeypatch.setattr("engine.detect.features._WINDOW", 60_000 // 64)
    parts = judge()

    for before, after in zip(whole[:2], parts[:2], strict=True):
        assert np.abs(before - after).mean() < 0.01
    for name in ("weighted", "rs"):
        assert whole[2][name] == pytest.approx(0.3, abs=0.1)
        assert parts[2][name] == pytest.approx(0.3, abs=0.1)


def test_one_empty_window_does_not_spoil_the_estimate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pure white says nothing about hidden data, but the rest of the picture still does."""
    monkeypatch.setattr("engine.detect.analysis._WINDOW", 20_000)
    pixels = np.asarray(landscape(300, 900)).copy()
    pixels[:300] = 255

    assert pixel_scores(pixels)["weighted"] is not None
    assert pixel_scores(np.full((900, 300, 3), 255, np.uint8))["weighted"] is None
