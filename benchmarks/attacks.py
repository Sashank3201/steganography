"""What can happen to an image on its way: the attack test bench.

Every attack takes a JPEG and returns the JPEG that a recipient or a leaker might pass on.
"""

import io
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance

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


def rotate(degrees: float) -> Attack:
    return Attack(
        f"Rotated by {degrees} degrees",
        lambda image: image.rotate(degrees, Image.Resampling.BICUBIC, expand=True),
    )


def screenshot() -> Attack:
    """Show the picture in a window, not at its own size, and capture the whole screen."""

    def change(image: Image.Image) -> Image.Image:
        screen = Image.new("RGB", (1920, 1080), (236, 238, 241))
        draw = ImageDraw.Draw(screen)
        draw.rectangle((0, 0, 1920, 70), fill=(45, 48, 56))
        for index in range(20):
            draw.text((30 + index * 95, 28), f"Menu {index}", fill="white")
        scale = min(1500 / image.width, 850 / image.height)
        shown = (round(image.width * scale), round(image.height * scale))
        screen.paste(image.resize(shown, Image.Resampling.BILINEAR), (210, 140))
        return screen

    return Attack("Screenshot", change)


def denoise() -> Attack:
    """Paint over fine textures, as "beautify" filters and AI enhancers do."""

    def change(image: Image.Image) -> Image.Image:
        pixels = np.asarray(image.convert("RGB"))
        return Image.fromarray(cv2.fastNlMeansDenoisingColored(pixels, None, 6, 6, 5, 15))

    return Attack("Denoised", change)


def bend(strength: float) -> Attack:
    """Push the picture around by a few pixels, differently everywhere."""

    def change(image: Image.Image) -> Image.Image:
        pixels = np.asarray(image.convert("RGB"))
        height, width = pixels.shape[:2]
        random = np.random.default_rng(0)
        x, y = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
        shifts = random.uniform(-strength, strength, (2, 5, 6)).astype(np.float32)
        x, y = (
            position + cv2.resize(shift, (width, height), interpolation=cv2.INTER_CUBIC)
            for position, shift in zip((x, y), shifts, strict=True)
        )
        bent = cv2.remap(pixels, x, y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        return Image.fromarray(np.asarray(bent, dtype=np.uint8))

    return Attack(f"Bent by up to {strength} pixels", change)


def photo_of_a_screen() -> Attack:
    """Imitate a photo of a monitor: tilted, slightly blurred, unevenly lit and noisy.

    Real photos of screens also show the grid of the monitor's pixels, which is missing here.
    """

    def change(image: Image.Image) -> Image.Image:
        pixels = np.asarray(image.convert("RGB"), dtype=np.float32)
        height, width = pixels.shape[:2]
        size = (2000, 1500)
        scale = min(1500 / width, 1200 / height)
        right, bottom = 250 + width * scale, 150 + height * scale
        inside = [[0, 0], [width, 0], [width, height], [0, height]]
        outside = [[250, 150], [right - 40, 90], [right, bottom], [200, bottom - 50]]
        tilt = cv2.getPerspectiveTransform(
            np.array(inside, dtype=np.float32), np.array(outside, dtype=np.float32)
        )
        photo = cv2.warpPerspective(
            pixels, tilt, size, flags=cv2.INTER_CUBIC, borderValue=(35, 35, 40)
        )
        photo = cv2.GaussianBlur(photo, (0, 0), 1.5)
        x, y = np.meshgrid(np.linspace(-0.5, 0.5, size[0]), np.linspace(-0.4, 0.4, size[1]))
        light = 1.05 - 0.5 * (x**2 + y**2) - 0.1 * x
        noise = np.random.default_rng(0).normal(0, 5, photo.shape)
        photo = np.clip(photo * light[:, :, None], 0, 255) + noise
        return Image.fromarray(np.clip(np.round(photo), 0, 255).astype(np.uint8))

    return Attack("Photo of a screen (simulated)", change)


def one_after_the_other(*attacks: Attack) -> Attack:
    """Several changes, but saved only once, with the quality of the last one."""

    def change(image: Image.Image) -> Image.Image:
        for attack in attacks:
            image = attack.change(image)
        return image

    name = ", ".join(attack.name for attack in attacks)
    return Attack(
        name[0] + name[1:].replace("C", "c").replace("R", "r"), change, attacks[-1].quality
    )


ATTACKS = [
    *(recompress(quality) for quality in (95, 85, 75, 60, 50, 40, 30)),
    *(noise(strength) for strength in (3, 6)),
    *(brightness(percent) for percent in (+10, -10, +20, -20)),
    *(contrast(percent) for percent in (+10, -10, +20, -20)),
    *(resize(percent) for percent in (75, 50)),
    *(crop(percent) for percent in (10, 30)),
]
