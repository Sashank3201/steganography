"""What does a message in robust mode survive?

Run with: uv run --group bench python -m benchmarks.robustness
"""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import repeat
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from benchmarks.attacks import ATTACKS, Attack
from benchmarks.common import PASSWORD, as_jpeg, prepare_engine
from benchmarks.photos import halved, photos
from engine.carriers.jpeg_dct import QimCarrier
from engine.carriers.jpeg_file import JpegImage
from engine.errors import StegError
from engine.stego import Mode, embed, extract
from tests.jpegs import jpeg_bytes, pixels_of

PHOTOS = 100
QUALITY = 90
MESSAGE = b"Meet at the usual place, 9pm"


def measure(cover: bytes, mode: Mode) -> list[bool]:
    """Hide a message and tell, for every attack, whether it can still be read afterwards."""
    stego = embed(cover, MESSAGE, PASSWORD, mode)
    return [_recovers(attack(stego)) for attack in ATTACKS]


def _recovers(jpeg: bytes) -> bool:
    try:
        return extract(jpeg, PASSWORD) == MESSAGE
    except StegError:
        return False


def quality(cover: bytes) -> tuple[float, float]:
    """Return the PSNR of a robust message, and how much larger it makes the file."""
    stego = embed(cover, MESSAGE, PASSWORD, Mode.ROBUST)
    error = np.mean((pixels_of(cover) - pixels_of(stego)) ** 2)
    return float(10 * np.log10(255**2 / error)), len(stego) / len(cover) - 1


def wrong_bits(cover: bytes) -> list[float]:
    """Fill every slot, to have enough bits to count, and see how many each attack flips."""
    carrier = QimCarrier(JpegImage.from_bytes(cover))
    slots = np.arange(carrier.n_slots)
    bits = np.random.default_rng(0).integers(0, 2, carrier.n_slots, dtype=np.uint8)
    carrier.write(slots, bits)
    full = carrier.to_bytes()

    def share(attack: Attack) -> float:
        attacked = QimCarrier(JpegImage.from_bytes(attack(full)))
        if attacked.n_slots != carrier.n_slots:
            return float("nan")  # The size changed, so the slots no longer line up.
        return float(np.mean((attacked.read(slots) > 0.5) != bits))

    return [share(attack) for attack in ATTACKS]


def document() -> bytes:
    """Return a page of black text on white, A4 at 150 dots per inch."""
    page = Image.new("RGB", (1240, 1754), "white")
    draw, font = ImageDraw.Draw(page), ImageFont.load_default(22)
    for line, y in enumerate(range(120, 1640, 34)):
        if line % 9:
            text = f"{line}. Quarterly results, confidential draft, please do not distribute. " * 2
            draw.text((110, y), text[: 70 + line * 7 % 25], fill="black", font=font)
    return jpeg_bytes(page, QUALITY)


def run(count: int = PHOTOS) -> dict[str, Any]:
    covers = [as_jpeg(halved(photo), QUALITY) for photo in photos(0, count)]
    page = document()
    with ProcessPoolExecutor(initializer=prepare_engine) as pool:
        robust = list(pool.map(measure, covers, repeat(Mode.ROBUST)))
        secret = list(pool.map(measure, covers[: count // 4], repeat(Mode.SECRET)))
        # The same page every time, but the message always ends up in other places.
        on_page = list(pool.map(measure, repeat(page, 20), repeat(Mode.ROBUST)))
        wrong = np.mean(list(pool.map(wrong_bits, covers)), axis=0)
        psnr, growth = np.transpose(list(pool.map(quality, covers)))
    return {
        "photos": count,
        "message size": len(MESSAGE),
        "psnr": {"average": psnr.mean(), "worst": psnr.min()},
        "file growth": growth.mean(),
        "attacks": {
            attack.name: {
                "robust": float(np.mean([result[index] for result in robust])),
                "secret": float(np.mean([result[index] for result in secret])),
                "document": float(np.mean([result[index] for result in on_page])),
                "wrong bits": None if np.isnan(wrong[index]) else float(wrong[index]),
            }
            for index, attack in enumerate(ATTACKS)
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", type=int, default=PHOTOS, help="use fewer for a quick look")
    print(json.dumps(run(parser.parse_args().photos), indent=2))


if __name__ == "__main__":
    main()
