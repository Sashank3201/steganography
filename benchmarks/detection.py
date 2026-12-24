"""How long can a message get before it is noticed, and how much does it change the picture?

Run with: uv run --group bench python -m benchmarks.detection
"""

import argparse
import io
import json
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from skimage.metrics import structural_similarity
from sklearn.metrics import roc_auc_score

from benchmarks.common import (
    PASSWORD,
    after_saving,
    as_jpeg,
    as_png,
    nonzero_brightness_values,
    prepare_engine,
)
from benchmarks.photos import HEIGHT, WIDTH, halved, photos
from benchmarks.training import Trainer, fair_scores, train_linear, train_trees
from engine.carriers.jpeg_file import JpegImage
from engine.carriers.png_lsb import PngCarrier
from engine.detect.analysis import analyze
from engine.detect.features import filter_features, histogram_features
from engine.detect.statistics import chance_of_even_pairs, rs_estimate, weighted_stego_estimate
from engine.errors import CapacityError
from engine.payload import OVERHEAD
from engine.stego import Mode, capacity, embed

PHOTOS = 500  # Of the ones that no shipped detector was trained on.
QUALITY = 90
ACCUSED = 0.95  # `steg analyze` should call one in twenty innocent photos this suspicious.

Detector = Callable[[bytes], NDArray[Any]]


@dataclass(frozen=True)
class Method:
    name: str
    mode: Mode
    is_png: bool
    sizes: tuple[int, ...]
    """Message sizes in bytes."""
    detectors: dict[str, tuple[Detector, Trainer | None]]
    """What each detector looks at, and how it learns. Statistical attacks do not need to."""


def _pixels(png: bytes) -> NDArray[np.uint8]:
    return PngCarrier.from_bytes(png).pixels


PIXEL_DETECTORS: dict[str, tuple[Detector, Trainer | None]] = {
    "Chi-square test": (lambda png: np.array([chance_of_even_pairs(_pixels(png))]), None),
    "RS analysis": (lambda png: np.array([rs_estimate(_pixels(png))]), None),
    "Weighted stego analysis": (
        lambda png: np.array([weighted_stego_estimate(_pixels(png)).share]),
        None,
    ),
}
COEFFICIENT_DETECTORS: dict[str, tuple[Detector, Trainer | None]] = {
    "Value histogram": (lambda jpeg: histogram_features(JpegImage.from_bytes(jpeg)), train_trees),
    "Fine patterns": (lambda jpeg: filter_features(JpegImage.from_bytes(jpeg)), train_linear),
}
METHODS = (
    Method("PNG", Mode.SECRET, True, tuple(2**n for n in range(7, 15)), PIXEL_DETECTORS),
    Method(
        "JPEG, plain", Mode.PLAIN, False, tuple(2**n for n in range(4, 11)), COEFFICIENT_DETECTORS
    ),
    Method(
        "JPEG, secret", Mode.SECRET, False, tuple(2**n for n in range(7, 14)), COEFFICIENT_DETECTORS
    ),
)


def _cover(photo: Path, method: Method) -> bytes:
    return as_png(halved(photo)) if method.is_png else as_jpeg(halved(photo), QUALITY)


def _decoded(image: bytes) -> NDArray[np.uint8]:
    with Image.open(io.BytesIO(image)) as opened:
        return np.asarray(opened.convert("RGB"))


def measure(photo: Path) -> list[dict[str, Any]]:
    """For each method, hide messages of every size and collect what the detectors would see."""
    results = []
    for method in METHODS:
        cover = _cover(photo, method)
        before = _decoded(cover)
        places = before.size if method.is_png else nonzero_brightness_values(cover)
        result: dict[str, Any] = {
            "clean": {name: look(cover) for name, (look, _) in method.detectors.items()},
            "altered": [],
            "psnr": [],
            "ssim": [],
            "rate": [8 * (size + OVERHEAD) / max(1, places) for size in method.sizes],
        }
        for size in method.sizes:
            try:
                stego = embed(cover, bytes(size), PASSWORD, method.mode)
            except CapacityError:
                stego = None
            after = before if stego is None else _decoded(stego)
            error = np.mean((before.astype(float) - after) ** 2)
            result["psnr"].append(10 * np.log10(255**2 / error) if error else np.nan)
            result["ssim"].append(
                structural_similarity(before, after, channel_axis=2) if error else np.nan
            )
            result["altered"].append(
                stego and {name: look(stego) for name, (look, _) in method.detectors.items()}
            )
        results.append(result)
    return results


def detection_rate(clean: NDArray[Any], altered: NDArray[Any], train: Trainer | None) -> float:
    """Return the AUC: how often a detector picks the altered one out of a clean and an altered
    picture. 0.5 is a coin toss and 1.0 is always right.

    The detectors that learn are trained for this method and message size only. Real attackers
    rarely know that much, so this is the worst case for whoever hides a message.
    """
    if train is not None:
        clean, altered = fair_scores(train, clean, altered)
    labels = np.repeat([0, 1], [len(clean), len(altered)])
    return float(roc_auc_score(labels, np.concatenate([clean.reshape(-1), altered.reshape(-1)])))


def capacities(photo: Path) -> list[int]:
    return [capacity(_cover(photo, method))[method.mode] for method in METHODS]


def accusations(photo: Path, number: int) -> dict[str, bool]:
    """Tell which innocent versions of a photo `steg analyze` finds suspicious."""
    random = np.random.default_rng(number)
    picture = halved(photo)
    once, twice = (int(quality) for quality in random.integers((60, 75), (99, 99)))
    saved_before = after_saving(picture, once)
    versions = {
        "PNG": as_png(picture),
        "PNG that was a JPEG before": as_png(saved_before),
        "JPEG saved once": as_jpeg(picture, twice),
        "JPEG saved twice": as_jpeg(saved_before, twice),
        "JPEG exactly as it was on the web": photo.read_bytes(),
    }
    return {name: analyze(image).suspicion >= ACCUSED for name, image in versions.items()}


def run(count: int = PHOTOS) -> dict[str, Any]:
    paths = photos(0, count)
    with ProcessPoolExecutor(initializer=prepare_engine) as pool:
        measured = list(pool.map(measure, paths, chunksize=2))
        jobs, places = [], []
        for number, method in enumerate(METHODS):
            for (index, _), name in product(enumerate(method.sizes), method.detectors):
                # Only photos that can hold the message count, with both their versions.
                pairs = [photo[number] for photo in measured if photo[number]["altered"][index]]
                clean = np.array([pair["clean"][name] for pair in pairs])
                altered = np.array([pair["altered"][index][name] for pair in pairs])
                jobs.append(pool.submit(detection_rate, clean, altered, method.detectors[name][1]))
                places.append((method.name, name))
        rates: dict[str, dict[str, list[float]]] = {method.name: {} for method in METHODS}
        for (method_name, detector), job in zip(places, jobs, strict=True):
            rates[method_name].setdefault(detector, []).append(job.result())

    # These two have to see the engine as users do, so they get fresh processes.
    with ProcessPoolExecutor() as pool:
        limits = np.array(list(pool.map(capacities, paths, chunksize=8)))
        accused = list(pool.map(accusations, paths, range(count), chunksize=4))

    return {
        "photos": count,
        "photo size": [WIDTH, HEIGHT],
        "jpeg quality": QUALITY,
        "methods": {
            method.name: {
                "sizes": method.sizes,
                "auc": rates[method.name],
                "capacity": np.percentile(limits[:, number], [10, 50, 90]).tolist(),
                **{
                    key: np.nanmean([photo[number][key] for photo in measured], axis=0).tolist()
                    for key in ("psnr", "ssim")
                },
                "rate": np.median([p[number]["rate"] for p in measured], axis=0).tolist(),
                "holds": [
                    sum(photo[number]["altered"][index] is not None for photo in measured)
                    for index in range(len(method.sizes))
                ],
            }
            for number, method in enumerate(METHODS)
        },
        "accused": {name: sum(photo[name] for photo in accused) / count for name in accused[0]},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", type=int, default=PHOTOS, help="use fewer for a quick look")
    print(json.dumps(run(parser.parse_args().photos), indent=2))


if __name__ == "__main__":
    main()
