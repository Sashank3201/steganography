"""What the server does for the page, done in the browser. Called by worker.js."""

import io
import secrets
import zipfile
from collections.abc import Callable, Sequence
from functools import cache, lru_cache
from typing import Any

from PIL import Image, ImageOps

from engine.crypto import KEY_SIZE
from engine.detect.analysis import analyze
from engine.errors import CarrierError, StegError
from engine.pictures import describe
from engine.stego import Mode, embed, extract
from engine.watermark.marks import Original
from engine.watermark.tracing import check_copy, trace
from service.worker.reports import Person, describe_analysis, describe_trace

MAX_PIXELS = 16_000_000
"""Browsers give a page less memory than a server has."""

MAX_COPIES = 20


def run(task: str, *values: Any) -> dict[str, Any]:
    """Do one thing for the page. What the visitor can do something about comes back as a text."""
    try:
        return {"result": _tasks()[task](*values)}
    except StegError as error:
        return {"problem": str(error)}


@cache
def _tasks() -> dict[str, Callable[..., Any]]:
    return {"mark": mark, "trace": trace_leak, "hide": hide, "read": read, "check": check}


def mark(picture: bytes, names: Sequence[str]) -> dict[str, Any]:
    """Give everybody a copy with a mark of their own. Also return what tracing needs later."""
    if len(names) > MAX_COPIES:
        raise CarrierError(f"The version in the browser makes at most {MAX_COPIES} copies.")
    content = _as_png(bytes(picture))
    original, key = _open(content), secrets.token_bytes(KEY_SIZE)
    copies = [original.copy(key, number) for number in range(len(names))]
    for number, copy in enumerate(copies):
        check_copy(original, copy, key, number)
    return {"original": content, "key": key, "copies": copies, "archive": _pack(names, copies)}


def trace_leak(original: bytes, key: bytes, names: Sequence[str], leak: bytes) -> dict[str, Any]:
    _refuse_large(bytes(leak))
    people = {number: Person(str(number), name) for number, name in enumerate(names)}
    result = trace(_open(bytes(original)), bytes(leak), bytes(key), list(people))
    return describe_trace(result, people)


def hide(picture: bytes, message: str, password: str) -> bytes:
    return embed(_as_png(bytes(picture)), message.encode(), password, Mode.SECRET)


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


def _as_png(picture: bytes) -> bytes:
    """Return the same picture as PNG, because browsers lack the library that changes JPEG files."""
    if _refuse_large(picture) == "PNG":
        return picture
    with Image.open(io.BytesIO(picture)) as image:
        upright = ImageOps.exif_transpose(image).convert("RGB")
    output = io.BytesIO()
    upright.save(output, "PNG", compress_level=1)
    return output.getvalue()


def _only_png(picture: bytes) -> bytes:
    if _refuse_large(picture) != "PNG":
        raise CarrierError(
            "In the browser, this needs a PNG file. The full version also reads JPEG."
        )
    return picture


def _refuse_large(picture: bytes) -> str:
    """Return the format of a picture, unless it needs more memory than a browser has."""
    description = describe(picture)
    if description.width * description.height > MAX_PIXELS:
        limit = MAX_PIXELS // 1_000_000
        raise CarrierError(f"In the browser, pictures may have at most {limit} megapixels.")
    return description.format


def _pack(names: Sequence[str], copies: Sequence[bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:  # Images hardly compress.
        for number, (name, copy) in enumerate(zip(names, copies, strict=True), start=1):
            simple = "".join(c if c.isalnum() or c in " -_," else "_" for c in name)
            archive.writestr(f"{number:02} {simple[:80]}.png", copy)
    return output.getvalue()
