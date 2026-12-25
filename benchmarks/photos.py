"""Real photos for training and testing: the Open Images validation set, licensed CC BY 2.0.

They are downloaded on first use.
"""

import hashlib
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

WIDTH, HEIGHT = 512, 320

_BUCKET = "https://open-images-dataset.s3.amazonaws.com/"
_CACHE = Path(__file__).parent / ".cache" / "photos"
_ENTRY = re.compile(r"<Key>validation/([0-9a-f]{16})\.jpg</Key>.*?<ETag>&quot;([0-9a-f]{32})&quot;")


def photos(first: int, count: int) -> list[Path]:
    """Return JPEG files of `count` suitable photos, skipping the first ones. Always the same."""
    _CACHE.mkdir(parents=True, exist_ok=True)
    found: list[Path] = []
    after = ""
    with ThreadPoolExecutor(32) as pool:
        while len(found) < first + count:
            listing = _download(f"?list-type=2&prefix=validation/&start-after=validation/{after}")
            # Ask for no more than needed: about nine in ten photos are suitable.
            missing = first + count - len(found)
            entries = _ENTRY.findall(listing.decode())[: missing + missing // 5 + 1]
            fetched = pool.map(_fetch, *zip(*entries, strict=True))
            found += [path for path in fetched if is_suitable(path)]
            after = entries[-1][0] + ".jpg"
    return found[first : first + count]


def is_suitable(photo: Path) -> bool:
    """Tell whether a photo is in colour and still large enough after halving it."""
    with Image.open(photo) as image:
        width, height = image.size
        return (
            image.mode == "RGB"
            and max(width, height) >= 2 * WIDTH
            and min(width, height) >= 2 * HEIGHT
        )


def halved(photo: Path) -> Image.Image:
    """Return the middle of the photo at half its size.

    Halving removes nearly all traces of the compression that the photo arrived with.
    """
    with Image.open(photo) as image:
        small = image.resize((image.width // 2, image.height // 2), Image.Resampling.LANCZOS)
    return _middle(small)


def at_original_size(photo: Path) -> Image.Image:
    """Return the middle of the photo as it is, with all traces of its history."""
    with Image.open(photo) as image:
        return _middle(image)


def _middle(image: Image.Image) -> Image.Image:
    if image.height > image.width:
        image = image.transpose(Image.Transpose.TRANSPOSE)
    left, top = (image.width - WIDTH) // 2, (image.height - HEIGHT) // 2
    return image.crop((left, top, left + WIDTH, top + HEIGHT))


def _fetch(name: str, checksum: str) -> Path:
    path = _CACHE / f"{name}.jpg"
    if not path.exists():
        content = _download(f"validation/{name}.jpg")
        if hashlib.md5(content, usedforsecurity=False).hexdigest() != checksum:
            raise OSError(f"Photo {name} arrived damaged.")
        partial = path.with_suffix(".partial")
        partial.write_bytes(content)
        partial.rename(path)
    return path


def _download(address: str) -> bytes:
    for attempt in range(5):
        try:
            # The address always starts with the one of the photo archive.
            # nosemgrep: dynamic-urllib-use-detected
            with urllib.request.urlopen(_BUCKET + address, timeout=60) as response:  # noqa: S310
                content: bytes = response.read()
            return content
        except OSError:  # With hundreds of downloads, a few connections drop.
            time.sleep(2**attempt)
    raise OSError(f"Could not download {_BUCKET + address}")
