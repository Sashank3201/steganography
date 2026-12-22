"""What can happen to an image on its way: the attack test bench.

Every attack takes a JPEG and returns the JPEG that a recipient or a leaker might pass on.
"""

import io
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageEnhance

RESAVE_QUALITY = 90  # Editing a JPEG means saving it again.


@dataclass(frozen=True)
class Attack:
    name: str
    change: Callable[[Image.Image], Image.Image]
    quality: int = RESAVE_QUALITY

    def __call__(self, jpeg: bytes) -> bytes:
        attacked = io.BytesIO()
        with Image.open(io.BytesIO(jpeg)) as image:
            self.change(image).save(attacked, "JPEG", quality=self.quality)
        return attacked.getvalue()

    def __str__(self) -> str:
        return self.name


def recompress(quality: int) -> Attack:
    return Attack(f"JPEG quality {quality}", lambda image: image, quality)


def resize(percent: int) -> Attack:
    def change(image: Image.Image) -> Image.Image:
        size = (image.width * percent // 100, image.height * percent // 100)
        return image.resize(size, Image.Resampling.LANCZOS)

    return Attack(f"Resize to {percent}%", change)


def crop(percent: int) -> Attack:
    """Cut off this much of the width and of the height, equally on all sides."""

    def change(image: Image.Image) -> Image.Image:
        x, y = image.width * percent // 200, image.height * percent // 200
        return image.crop((x, y, image.width - x, image.height - y))

    return Attack(f"Crop by {percent}%", change)


def noise(strength: float) -> Attack:
    def change(image: Image.Image) -> Image.Image:
        pixels = np.asarray(image)
        noisy = pixels + np.random.default_rng(0).normal(0, strength, pixels.shape)
        return Image.fromarray(np.clip(np.round(noisy), 0, 255).astype(np.uint8))

    return Attack(f"Noise, strength {strength}", change)


def brightness(percent: int) -> Attack:
    return Attack(
        f"Brightness {percent:+}%",
        lambda image: ImageEnhance.Brightness(image).enhance(1 + percent / 100),
    )


def contrast(percent: int) -> Attack:
    return Attack(
        f"Contrast {percent:+}%",
        lambda image: ImageEnhance.Contrast(image).enhance(1 + percent / 100),
    )


ATTACKS = [
    *(recompress(quality) for quality in (95, 85, 75, 60, 50, 40, 30)),
    *(noise(strength) for strength in (3, 6)),
    *(brightness(percent) for percent in (+10, -10, +20, -20)),
    *(contrast(percent) for percent in (+10, -10, +20, -20)),
    *(resize(percent) for percent in (75, 50)),
    *(crop(percent) for percent in (10, 30)),
]
