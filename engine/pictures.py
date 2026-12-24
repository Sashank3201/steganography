"""Look at images from untrusted sources, without wanting to change them."""

import io
import warnings
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from PIL import Image, UnidentifiedImageError

from engine.carriers.base import TOO_LARGE, check_size
from engine.carriers.jpeg_file import START_OF_IMAGE, check_jpeg
from engine.carriers.png_lsb import PNG_SIGNATURE, PngCarrier
from engine.errors import CarrierError

# Leaks come from the web, where WebP is common.
FORMATS = ("JPEG", "PNG", "WEBP")

# How much red, green and blue add to the brightness, as JPEG files define it.
_WEIGHTS = (0.299, 0.587, 0.114)


@dataclass(frozen=True)
class Description:
    format: str
    width: int
    height: int


def describe(data: bytes) -> Description:
    """Tell what kind of image this is from its first bytes, or raise CarrierError.

    This is quick and safe, but the rest of the file may still turn out to be damaged.
    """
    with _open(data) as image:
        return Description(str(image.format), image.width, image.height)


def brightness(data: bytes) -> NDArray[np.float32]:
    """Decode an image and return how bright each pixel is, from 0 to 255, or raise CarrierError."""
    if data.startswith(PNG_SIGNATURE):
        return brightness_of(PngCarrier.from_bytes(data).pixels)
    if data.startswith(START_OF_IMAGE):
        check_jpeg(data)
    with _open(data) as image:
        try:
            return brightness_of(np.asarray(image.convert("RGB")))
        except Exception as error:  # Malformed files make Pillow raise almost anything.
            raise CarrierError("This image is damaged and cannot be read.") from error


def brightness_of(pixels: NDArray[np.uint8]) -> NDArray[np.float32]:
    """Return the brightness of height x width x colours, for one colour or three."""
    if pixels.shape[2] == 1:
        return pixels[:, :, 0].astype(np.float32)
    values = np.zeros(pixels.shape[:2], dtype=np.float32)
    for colour, weight in enumerate(_WEIGHTS):  # One at a time, because pictures can be large.
        values += pixels[:, :, colour] * np.float32(weight)
    return values


def _open(data: bytes) -> Image.Image:
    """Read the start of an image and check its size. The pixels are decoded when needed."""
    with warnings.catch_warnings():
        # Pillow warns about odd files; anything that matters is raised as an error.
        warnings.simplefilter("ignore")
        try:
            image = Image.open(io.BytesIO(data), formats=FORMATS)
        except UnidentifiedImageError:
            raise CarrierError("Only JPEG, PNG and WebP images are supported.") from None
        except Image.DecompressionBombError:
            raise CarrierError(TOO_LARGE) from None
        except Exception as error:
            raise CarrierError("This image is damaged and cannot be read.") from error
    check_size(image.width, image.height)
    return image
