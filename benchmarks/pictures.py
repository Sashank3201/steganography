"""Sample pictures for the benchmarks: photos that ship with two Python libraries, and a page."""

import skimage.data
from PIL import Image, ImageDraw, ImageFont
from sklearn.datasets import load_sample_images

from tests.jpegs import jpeg_bytes

COVER_QUALITY = 90


def covers() -> dict[str, bytes]:
    """Return JPEG files by name."""
    arrays = {
        "astronaut": skimage.data.astronaut(),
        "camera": skimage.data.camera(),
        "cat": skimage.data.chelsea(),
        "coffee": skimage.data.coffee(),
        "coins": skimage.data.coins(),
        "galaxies": skimage.data.hubble_deep_field(),
        "moon": skimage.data.moon(),
        "motorcycle": skimage.data.stereo_motorcycle()[0],
        "rocket": skimage.data.rocket(),
        "tissue": skimage.data.immunohistochemistry(),
        "flower": load_sample_images().images[1],
        "temple": load_sample_images().images[0],
    }
    pictures = {name: Image.fromarray(array) for name, array in arrays.items()}
    pictures["document"] = _document()
    return {name: jpeg_bytes(picture, COVER_QUALITY) for name, picture in pictures.items()}


def _document() -> Image.Image:
    page = Image.new("RGB", (1240, 1754), "white")  # A4 at 150 dots per inch.
    draw, font = ImageDraw.Draw(page), ImageFont.load_default(22)
    for line, y in enumerate(range(120, 1640, 34)):
        if line % 9:
            text = f"{line}. Quarterly results, confidential draft, please do not distribute. " * 2
            draw.text((110, y), text[: 70 + line * 7 % 25], fill="black", font=font)
    return page
