"""Train the detectors behind `steg analyze` and write them to engine/detect/detectors.npz.

Run with: uv run --group bench python -m benchmarks.train_detectors
This takes about 25 minutes. It is only needed after changing the features or a hiding method.
"""

from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from itertools import repeat
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from benchmarks.common import (
    after_saving,
    as_jpeg,
    hide_bits,
    nonzero_brightness_values,
    prepare_engine,
)
from benchmarks.photos import at_original_size, halved, photos
from benchmarks.training import fair_scores, train_linear, train_trees
from engine.carriers.jpeg_file import JpegImage
from engine.detect.analysis import DETECTORS_FILE, pixel_scores
from engine.detect.features import filter_features, histogram_features
from engine.detect.models import CleanScores, Stored, save_arrays
from engine.stego import Mode

# Each detector learns all qualities it will be responsible for. One that only knew the quality in
# the middle would accuse more than one in ten innocent photos of the qualities around it.
QUALITY_RANGES = {75: (65, 80), 85: (81, 87), 90: (88, 92), 95: (93, 96), 98: (97, 100)}

# The first 500 photos are for testing. A detector must never have seen them.
FIRST_PHOTO, PHOTOS = 500, 800


def versions(photo: Path, random: np.random.Generator) -> list[Image.Image]:
    """Return the photo with three different histories.

    A photo from the web has usually been a JPEG before, and may have been resized or not. All of
    this leaves traces that have nothing to do with hidden data. A detector that only knows clean
    halved photos would accuse two out of three that were simply saved twice.
    """
    small = halved(photo)
    return [small, after_saving(small, int(random.integers(60, 99))), at_original_size(photo)]


def measure_jpeg(photo: Path, number: int, detector: int) -> list[list[NDArray[np.float32]]]:
    """For all versions, return each kind of features for the clean and for an altered picture."""
    random = np.random.default_rng([detector, number])
    lowest, highest = QUALITY_RANGES[detector]
    result = []
    for picture in versions(photo, random):
        cover = as_jpeg(picture, int(random.integers(lowest, highest + 1)))
        nonzero = nonzero_brightness_values(cover)
        plain_bits = nonzero * np.exp(random.uniform(np.log(0.01), np.log(0.05)))
        plain = hide_bits(cover, plain_bits, Mode.PLAIN, random)
        secret = hide_bits(cover, nonzero * random.uniform(0.2, 0.6), Mode.SECRET, random)
        clean = JpegImage.from_bytes(cover)
        result.append(
            [
                histogram_features(clean),
                histogram_features(JpegImage.from_bytes(plain)),
                filter_features(clean),
                filter_features(JpegImage.from_bytes(secret)),
            ]
        )
    return result


def measure_png(photo: Path, number: int) -> list[dict[str, float | None]]:
    """Return the scores of all versions of a clean photo."""
    random = np.random.default_rng(number)
    return [pixel_scores(np.asarray(version)) for version in versions(photo, random)]


def rank(scores: Iterable[float]) -> CleanScores:
    return CleanScores(np.sort(np.fromiter(scores, np.float32)))


def overall(checks: list[tuple[CleanScores, NDArray[Any]]]) -> CleanScores:
    """Return how high the highest suspicion of several checks gets for clean photos."""
    suspicions = [[clean.suspicion(score) for score in scores] for clean, scores in checks]
    return rank(np.max(suspicions, axis=0))


def prepare_png(pool: ProcessPoolExecutor, paths: list[Path], numbers: range) -> dict[str, Stored]:
    """The statistical attacks need no training, only the scores of clean photos to compare with."""
    groups: dict[str, Stored] = {}
    reports = [report for photo in pool.map(measure_png, paths, numbers) for report in photo]
    checks = []
    for name in reports[0]:
        scores = np.array([report[name] for report in reports], dtype=np.float32)
        # Where a check cannot tell, it raises no suspicion.
        clean = groups[f"png/{name}"] = rank(scores[~np.isnan(scores)])
        checks.append((clean, np.nan_to_num(scores, nan=-np.inf)))
    groups["png/overall"] = overall(checks)
    return groups


def train_jpeg(
    pool: ProcessPoolExecutor, paths: list[Path], numbers: range, detector: int
) -> dict[str, Stored]:
    groups: dict[str, Stored] = {}
    measured = list(pool.map(measure_jpeg, paths, numbers, repeat(detector), chunksize=4))
    checks = []
    for kind, train, column in (("histogram", train_trees, 0), ("filter", train_linear, 2)):
        clean_pictures, altered = (
            np.array([[version[i] for version in photo] for photo in measured])
            for i in (column, column + 1)
        )
        scores, _ = fair_scores(train, clean_pictures, altered)
        clean = rank(scores.reshape(-1))
        checks.append((clean, scores.reshape(-1)))
        features = clean_pictures.shape[-1]
        groups[f"jpeg/{detector}/{kind}"] = train(
            clean_pictures.reshape(-1, features), altered.reshape(-1, features)
        )
        groups[f"jpeg/{detector}/{kind}/clean"] = clean
    groups[f"jpeg/{detector}/overall"] = overall(checks)
    return groups


def main() -> None:
    paths = photos(FIRST_PHOTO, PHOTOS)
    numbers = range(FIRST_PHOTO, FIRST_PHOTO + PHOTOS)
    with ProcessPoolExecutor(initializer=prepare_engine) as pool:
        groups = prepare_png(pool, paths, numbers)
        print("PNG done", flush=True)
        for detector in QUALITY_RANGES:
            groups |= train_jpeg(pool, paths, numbers, detector)
            print(f"Detectors around JPEG quality {detector} done", flush=True)
    save_arrays(DETECTORS_FILE, groups)
    print(f"Wrote {DETECTORS_FILE} ({DETECTORS_FILE.stat().st_size // 1000} kB)")


if __name__ == "__main__":
    main()
