"""Helpers shared by the benchmarks."""

import io

import numpy as np
from PIL import Image
from threadpoolctl import threadpool_limits

import engine.carriers.jpeg_dct
import engine.crypto
from engine.carriers.jpeg_file import JpegImage
from engine.errors import CapacityError
from engine.payload import OVERHEAD
from engine.stego import Mode, embed

PASSWORD = "benchmark password"  # noqa: S105 - protects nothing


def prepare_engine() -> None:
    """Make the engine suitable for hiding thousands of messages. Call this in every process."""
    # Deriving keys is slow on purpose, to protect passwords. It has no influence on the images.
    engine.crypto.ARGON2_ITERATIONS, engine.crypto.ARGON2_MEMORY_KIB = 1, 64
    # Secret mode refuses messages that would stand out. Benchmarks have to go beyond that.
    engine.carriers.jpeg_dct.BITS_PER_NONZERO = 100
    # The benchmarks already keep every core busy, so NumPy must not start more threads.
    threadpool_limits(1)


def as_jpeg(picture: Image.Image, quality: int) -> bytes:
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=quality)
    return buffer.getvalue()


def as_png(picture: Image.Image) -> bytes:
    buffer = io.BytesIO()
    picture.save(buffer, "PNG", compress_level=1)
    return buffer.getvalue()


def after_saving(picture: Image.Image, quality: int) -> Image.Image:
    """Return what is left of a picture after saving it as JPEG and opening it again."""
    with Image.open(io.BytesIO(as_jpeg(picture, quality))) as saved:
        return saved.convert("RGB")


def hide_bits(cover: bytes, bits: float, mode: Mode, random: np.random.Generator) -> bytes:
    """Hide a random message so that about this many bits are hidden in total."""
    message = random.bytes(max(0, round(bits / 8) - OVERHEAD))
    try:
        return embed(cover, message, PASSWORD, mode)
    except CapacityError:
        return cover  # A photo of nothing but sky cannot even hold an empty message.


def nonzero_brightness_values(jpeg: bytes) -> int:
    """Count what embedding rates in JPEG files refer to: coefficients other than 0 and averages."""
    luma = JpegImage.from_bytes(jpeg).components[0]
    return int(np.count_nonzero(luma)) - int(np.count_nonzero(luma[:, :, 0, 0]))
