"""How often is a leak traced to the right recipient, and does an innocent one ever match?

Run with: uv run --group bench python -m benchmarks.tracing
"""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from typing import Any

import cv2
import numpy as np
from PIL import Image
from skimage.metrics import structural_similarity

from benchmarks.attacks import (
    ATTACKS,
    Attack,
    bend,
    crop,
    denoise,
    one_after_the_other,
    photo_of_a_screen,
    recompress,
    resize,
    rotate,
    screenshot,
)
from benchmarks.common import as_jpeg, prepare_engine
from benchmarks.pages import page
from benchmarks.photos import photos
from engine.pictures import brightness
from engine.watermark.marks import Original
from engine.watermark.tracing import trace
from tests.jpegs import pixels_of

PHOTOS = 100
PAGES = 12
RECIPIENTS = 20
CROWD = 10_000
"""How many innocent recipients to compare with each photo."""

LEAKS = [
    *ATTACKS,
    resize(25),
    crop(50),
    rotate(3),
    denoise(),
    bend(2),
    screenshot(),
    photo_of_a_screen(),
    one_after_the_other(crop(30), resize(50), recompress(50)),
]
BLENDS = (2, 5, 10, 20)
SIGMAS = (1, 2, 3, 4, 5)


def prepare() -> None:
    prepare_engine()
    cv2.setNumThreads(1)


def follow(original_file: bytes, number: int) -> dict[str, Any]:
    """Mark copies of one picture, leak them in every way, and trace every leak."""
    original = Original(original_file)
    random = np.random.default_rng(number)
    key = random.bytes(32)
    recipients = [int(mark) for mark in random.integers(0, 2**64, RECIPIENTS, dtype=np.uint64)]
    leaker = recipients[number % RECIPIENTS]
    copy = original.copy(key, leaker)

    def named(leak: bytes) -> list[int]:
        return [match.mark_id for match in trace(original, leak, key, recipients).matches]

    def outcome(attack: Attack) -> str:
        found = named(attack(copy))
        if set(found) - {leaker}:
            return "wrong"
        return "found" if found else "nobody"

    blends = {}
    total = np.zeros(pixels_of(copy).shape, dtype=np.int32)
    for count, recipient in enumerate(recipients[: max(BLENDS)], start=1):
        total += pixels_of(original.copy(key, recipient)).astype(np.int32)
        if count in BLENDS:
            average = Image.fromarray(np.round(total / count).astype(np.uint8))
            blends[count] = named(as_jpeg(average, 75))
    before, after = brightness(original_file), brightness(copy)
    return {
        "leaks": [outcome(attack) for attack in LEAKS],
        # Nobody may be named for a picture that carries no mark, or the mark of another campaign.
        "unmarked": named(original_file) + named(Original(original_file).copy(key[::-1], leaker)),
        "blends": [len(set(blends[n]) & set(recipients[:n])) / n for n in BLENDS],
        "wrongly blended": [len(set(blends[n]) - set(recipients[:n])) for n in BLENDS],
        "psnr": 10 * np.log10(255**2 / np.mean((pixels_of(original_file) - pixels_of(copy)) ** 2)),
        "ssim": structural_similarity(
            before,
            after,
            data_range=255,
            gaussian_weights=True,
            sigma=1.5,
            use_sample_covariance=False,
        ),
        "file growth": len(copy) / len(original_file) - 1,
    }


def crowd(original_file: bytes, number: int) -> list[float]:
    """Compare a leak with thousands of recipients who have nothing to do with it."""
    original = Original(original_file)
    key = np.random.default_rng(number).bytes(32)
    leak = recompress(75)(original.copy(key, CROWD))
    return [score.sigmas for score in trace(original, leak, key, range(CROWD)).scores]


def run(count: int = PHOTOS) -> dict[str, Any]:
    originals = [photo.read_bytes() for photo in photos(0, count)]
    pages = [as_jpeg(page(seed), 90) for seed in range(max(2, PAGES * count // PHOTOS))]
    with ProcessPoolExecutor(initializer=prepare) as pool:
        results = list(pool.map(follow, originals, range(count)))
        on_pages = list(pool.map(follow, pages, range(len(pages))))
        innocent = np.concatenate(list(pool.map(crowd, originals, range(count))))

    def share(group: list[dict[str, Any]], index: int, outcome: str = "found") -> float:
        return float(np.mean([result["leaks"][index] == outcome for result in group]))

    everything = results + on_pages
    return {
        "photos": count,
        "pages": len(pages),
        "recipients": RECIPIENTS,
        "psnr": {
            "average": float(np.mean([result["psnr"] for result in results])),
            "worst": float(np.min([result["psnr"] for result in results])),
        },
        "ssim": float(np.mean([result["ssim"] for result in results])),
        "file growth": float(np.mean([result["file growth"] for result in results])),
        "leaks": {
            attack.name: {"photos": share(results, index), "pages": share(on_pages, index)}
            for index, attack in enumerate(LEAKS)
        },
        "blends": {
            str(size): {
                "named": float(np.mean([result["blends"][index] for result in results])),
                "somebody named": float(
                    np.mean([result["blends"][index] > 0 for result in results])
                ),
            }
            for index, size in enumerate(BLENDS)
        },
        "wrongly named": sum(
            result["leaks"].count("wrong")
            + len(result["unmarked"])
            + sum(result["wrongly blended"])
            for result in everything
        ),
        "traces": len(everything) * (len(LEAKS) + 2 + len(BLENDS)),
        "innocent": {
            "recipients": innocent.size,
            "highest": float(innocent.max()),
            "above": {str(limit): float(np.mean(innocent > limit)) for limit in SIGMAS},
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", type=int, default=PHOTOS, help="use fewer for a quick look")
    print(json.dumps(run(parser.parse_args().photos), indent=2))


if __name__ == "__main__":
    main()
