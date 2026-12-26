"""What the server does for the page, done in the browser. Called by worker.js."""

import io
import secrets
import zipfile
from collections.abc import Callable, Sequence
from functools import cache, lru_cache
from typing import Any

import cv2
from PIL import Image, ImageOps

from engine.carriers.jpeg_file import START_OF_IMAGE, check_jpeg
from engine.carriers.png_lsb import PNG_SIGNATURE, open_png
from engine.crypto import KEY_SIZE
from engine.detect.analysis import analyze
from engine.errors import CarrierError, StegError
from engine.pictures import describe
from engine.stego import Mode, embed, extract
from engine.watermark.marks import Original
from engine.watermark.tracing import check_copy, trace
from service.worker.reports import Person, describe_analysis, describe_trace

COMFORTABLE_PIXELS = 4_000_000
"""Larger pictures are made smaller before anything is added, because phones would take too long."""

MAX_PIXELS = 16_000_000
"""The most that this reads. Browsers give a page less memory than a server has."""

MAX_COPIES = 20


def run(task: str, *values: Any) -> dict[str, Any]:
    """Do one thing for the page. What the visitor can do something about comes back as a text."""
    try:
        return {"result": _tasks()[task](*values)}
    except StegError as error:
        return {"problem": str(error)}
    except (MemoryError, cv2.error):  # OpenCV has an error of its own for this.
        return {"problem": "Your browser does not have enough memory for this picture."}


@cache
def _tasks() -> dict[str, Callable[..., Any]]:
    return {
        "mark": mark,
        "warm_up": warm_up,
        "copies": copies_of,
        "pack": pack,
        "trace": trace_leak,
        "hide": hide,
        "read": read,
        "check": check,
    }


def mark(picture: bytes, names: Sequence[str]) -> dict[str, Any]:
    """Give everybody a copy with a mark of their own. Also return what tracing needs later."""
    if not 1 <= len(names) <= MAX_COPIES:
        raise StegError(f"In the browser, 1 to {MAX_COPIES} people can get a copy.")
    if len(set(names)) < len(names):
        raise StegError("Two people have the same name. Then nobody could tell them apart later.")
    content = _as_png(bytes(picture), COMFORTABLE_PIXELS)
    original, key = _open(content), secrets.token_bytes(KEY_SIZE)
    copies = [original.copy(key, number) for number in range(len(names))]
    for number, copy in enumerate(copies):
        check_copy(original, copy, key, number)
    return {"original": content, "key": key, "copies": copies}


def warm_up(original: bytes) -> None:
    """Find the features of an original now, so that the first leak is traced faster."""
    _ = _open(bytes(original)).features


def copies_of(original: bytes, key: bytes, numbers: Sequence[int]) -> list[bytes]:
    """Make the copies of some people again. They are the same as the first time."""
    return [_open(bytes(original)).copy(bytes(key), number) for number in numbers]


def pack(names: Sequence[str], copies: Sequence[bytes]) -> bytes:
    """Put all copies into one ZIP file."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:  # Images hardly compress.
        for number, (name, copy) in enumerate(zip(names, copies, strict=True), start=1):
            simple = "".join(c if c.isalnum() or c in " -_," else "_" for c in name)
            archive.writestr(f"{number:02} {simple[:80]}.png", bytes(copy))
    return output.getvalue()


def trace_leak(original: bytes, key: bytes, names: Sequence[str], leak: bytes) -> dict[str, Any]:
    found = bytes(leak)
    if _pixels(found) > MAX_PIXELS:
        found = _as_png(found, MAX_PIXELS)
    people = {number: Person(str(number), name) for number, name in enumerate(names)}
    result = trace(_open(bytes(original)), found, bytes(key), list(people))
    return describe_trace(result, people)


def hide(picture: bytes, message: str, password: str) -> dict[str, bytes]:
    """Return the picture with the message, and without it, to compare the two."""
    cover = _as_png(bytes(picture), COMFORTABLE_PIXELS)
    return {"before": cover, "after": embed(cover, message.encode(), password, Mode.SECRET)}


def read(picture: bytes, password: str) -> bytes | str:
    """Return the message as a text, or as bytes if it is not one."""
    message = extract(_only_png(bytes(picture)), password)
    try:
        return message.decode()
    except UnicodeDecodeError:
        return message


def check(picture: bytes) -> dict[str, Any]:
    return describe_analysis(analyze(_only_png(bytes(picture))))


@lru_cache(maxsize=1)
def _open(original: bytes) -> Original:
    """Remember the last one, because finding its features takes a moment."""
    return Original(original)


def _as_png(picture: bytes, most_pixels: int) -> bytes:
    """Return the same picture as a PNG file, made smaller if it is too large.

    Browsers lack the library that changes JPEG files.
    """
    kind = describe(picture)
    shrink = min(1.0, (most_pixels / (kind.width * kind.height)) ** 0.5)
    if kind.format == "PNG" and shrink == 1:
        return picture
    size = int(kind.width * shrink), int(kind.height * shrink)
    if kind.format == "PNG":
        image = open_png(picture)
        image.thumbnail(size, Image.Resampling.LANCZOS)
    else:
        image = _open_photo(picture, size)
    output = io.BytesIO()
    image.save(output, "PNG", compress_level=1)
    return output.getvalue()


def _open_photo(picture: bytes, size: tuple[int, int]) -> Image.Image:
    """Decode a JPEG or WebP file, in the given size at most, and turn it upright."""
    if picture.startswith(START_OF_IMAGE):
        check_jpeg(picture)
    try:
        with Image.open(io.BytesIO(picture)) as image:
            # Decodes no more detail than the size needs, which saves a lot of memory.
            image.thumbnail(size, Image.Resampling.LANCZOS)
            return ImageOps.exif_transpose(image).convert("RGB")
    except Exception as error:  # Malformed files make Pillow raise almost anything.
        raise CarrierError("This image is damaged and cannot be read.") from error


def _only_png(picture: bytes) -> bytes:
    if _pixels(picture) > MAX_PIXELS:
        limit = MAX_PIXELS // 1_000_000
        raise CarrierError(f"In the browser, pictures may have at most {limit} megapixels.")
    if not picture.startswith(PNG_SIGNATURE):
        raise CarrierError("Here, this needs a PNG file. The full version also reads JPEG files.")
    return picture


def _pixels(picture: bytes) -> int:
    kind = describe(picture)
    return kind.width * kind.height
