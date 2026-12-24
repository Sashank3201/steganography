"""Builders for test JPEGs."""

import io
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw


def jpeg_bytes(image: Image.Image, quality: int = 90, **options: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality, **options)
    return buffer.getvalue()


def recompress(jpeg: bytes, quality: int) -> bytes:
    with Image.open(io.BytesIO(jpeg)) as image:
        return jpeg_bytes(image, quality)


def scene(width: int = 320, height: int = 280, mode: str = "RGB", seed: int = 0) -> Image.Image:
    """Smooth areas, edges and fine texture, like a photo."""
    random = np.random.default_rng(seed)
    coarse = random.integers(40, 215, (6, 7, 3), dtype=np.uint8)
    smooth = Image.fromarray(coarse).resize((width, height), Image.Resampling.BICUBIC)
    pixels = np.asarray(smooth) + random.normal(0, 4, (height, width, 1))
    image = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(image)
    draw.rectangle((width // 5, height // 4, width // 2, height // 2), fill=(200, 60, 40))
    ring = (width // 2, height // 3, width * 9 // 10, height * 9 // 10)
    draw.ellipse(ring, outline=(20, 30, 90), width=4)
    return image.convert(mode)


def landscape(width: int = 480, height: int = 360, seed: int = 0) -> Image.Image:
    """Shapes of every size laid over each other, like leaves, clouds or a crowd in a photo."""
    random = np.random.default_rng(seed)
    pixels = np.zeros((height, width, 3))
    for size in (4, 8, 16, 32, 64, 128):
        coarse = random.normal(0, size**0.7, (height // size + 2, width // size + 2, 3))
        for channel in range(3):
            layer = Image.fromarray(coarse[:, :, channel].astype(np.float32))
            layer = layer.resize((width, height), Image.Resampling.BICUBIC)
            pixels[:, :, channel] += np.asarray(layer)
    return Image.fromarray(np.clip(pixels + 128, 0, 255).astype(np.uint8))


def document(width: int = 480, height: int = 360) -> Image.Image:
    """Black text on a pure white page."""
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    for line, y in enumerate(range(20, height - 20, 18)):
        draw.text((20, y), f"{line}. Confidential draft, do not distribute " * 2, fill="black")
    return image


def pixels_of(image: bytes) -> NDArray[np.int64]:
    with Image.open(io.BytesIO(image)) as opened:
        return np.asarray(opened).astype(np.int64)
