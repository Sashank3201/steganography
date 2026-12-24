"""Real photos for training and testing: the Open Images validation set, licensed CC BY 2.0.

They are downloaded on first use. Halving their size removes nearly all traces of the JPEG
compression they arrive with, which would otherwise confuse the detectors.
"""

import hashlib
import io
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
    """Return PNG files of `count` suitable photos, skipping the first ones. Always the same."""
    _CACHE.mkdir(parents=True, exist_ok=True)
    found: list[Path] = []
    after = ""
    with ThreadPoolExecutor(32) as pool:
        while len(found) < first + count:
            listing = _download(f"?list-type=2&prefix=validation/&start-after=validation/{after}")
            # Ask for no more than needed: about nine in ten photos are suitable.
            missing = first + count - len(found)
            entries = _ENTRY.findall(listing.decode())[: missing + missing // 5 + 1]
            found += [path for path in pool.map(_fetch, *zip(*entries, strict=True)) if path]
            after = entries[-1][0] + ".jpg"
    return found[first : first + count]


def prepare(jpeg: bytes) -> Image.Image | None:
    """Halve a photo and cut out the middle, or return None if it is too small or not in colour."""
    with Image.open(io.BytesIO(jpeg)) as photo:
        if photo.mode != "RGB" or max(photo.size) < 2 * WIDTH or min(photo.size) < 2 * HEIGHT:
            return None
        small = photo.resize((photo.width // 2, photo.height // 2), Image.Resampling.LANCZOS)
    if small.height > small.width:
        small = small.transpose(Image.Transpose.TRANSPOSE)
    left, top = (small.width - WIDTH) // 2, (small.height - HEIGHT) // 2
    return small.crop((left, top, left + WIDTH, top + HEIGHT))


def _fetch(name: str, checksum: str) -> Path | None:
    path, unsuitable = _CACHE / f"{name}.png", _CACHE / f"{name}.unsuitable"
    if unsuitable.exists():
        return None
    if not path.exists():
        jpeg = _download(f"validation/{name}.jpg")
        if hashlib.md5(jpeg, usedforsecurity=False).hexdigest() != checksum:
            raise OSError(f"Photo {name} arrived damaged.")
        prepared = prepare(jpeg)
        if prepared is None:
            unsuitable.touch()
            return None
        partial = path.with_suffix(".partial")
        prepared.save(partial, "PNG", compress_level=1)
        partial.rename(path)
    return path


def _download(address: str) -> bytes:
    for attempt in range(5):
        try:
            # The address always starts with https.
            with urllib.request.urlopen(_BUCKET + address, timeout=60) as response:  # noqa: S310
                content: bytes = response.read()
            return content
        except OSError:  # With hundreds of downloads, a few connections drop.
            time.sleep(2**attempt)
    raise OSError(f"Could not download {_BUCKET + address}")
