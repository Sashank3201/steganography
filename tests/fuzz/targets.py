"""What to throw damaged data at, and what has to hold for every input.

Refusing an input with a StegError is fine. Any other error, a hang or a crash is a bug.
"""

import contextlib
import io
import struct
from collections.abc import Callable, Iterable

import numpy as np

import engine.crypto
from engine.carriers.jpeg_file import JpegImage
from engine.carriers.png_lsb import PngCarrier
from engine.detect.analysis import analyze
from engine.errors import StegError
from engine.payload import HEADER_SIZE, open_header, seal, unseal
from engine.pictures import brightness, describe
from engine.stego import Mode, capacity, embed, extract
from engine.watermark.marks import Original
from engine.watermark.tracing import trace
from tests.images import png_bytes, png_chunks, png_from_chunks
from tests.jpegs import jpeg_bytes, landscape, scene

PASSWORD = "correct horse battery"
ORIGINAL = Original(jpeg_bytes(landscape(96, 64)))


def prepare() -> None:
    """Deriving keys is slow on purpose. While fuzzing, that would only slow down the search."""
    engine.crypto.ARGON2_ITERATIONS, engine.crypto.ARGON2_MEMORY_KIB = 1, 64


def jpeg(data: bytes) -> None:
    """Whatever is accepted can be saved, and is still the same picture afterwards."""
    image = JpegImage.from_bytes(data)
    again = JpegImage.from_bytes(image.to_bytes())
    assert (again.width, again.height) == (image.width, image.height)
    for before, after in zip(image.components, again.components, strict=True):
        assert np.array_equal(before, after)


def png(data: bytes) -> None:
    """The same for PNG files. Without repaired checksums, nearly all inputs would fail there."""
    carrier = PngCarrier.from_bytes(_with_valid_checksums(data))
    again = PngCarrier.from_bytes(carrier.to_bytes())
    assert np.array_equal(carrier.pixels, again.pixels)


def picture(data: bytes) -> None:
    """The quick look and the full decoding agree on the size."""
    description = describe(data)
    values = brightness(data)
    assert values.shape == (description.height, description.width)
    assert np.isfinite(values).all()


def hidden(data: bytes) -> None:
    """Nobody who opens a stranger's image gets anything but a message or a clear refusal."""
    capacity(data)
    extract(data, PASSWORD)


def detector(data: bytes) -> None:
    report = analyze(data)
    assert 0 <= report.suspicion <= 1


def leak(data: bytes) -> None:
    """Nobody is ever blamed for a picture that has nothing to do with them."""
    result = trace(ORIGINAL, data, bytes(32), [1, 2, 3])
    assert not result.matches
    assert 0 <= result.visible <= 1


def payload(data: bytes) -> None:
    """A payload that was changed anywhere never opens."""
    salt, rest = data[:16].ljust(16, b"\0"), data[16:]
    header, body = rest[:HEADER_SIZE].ljust(HEADER_SIZE, b"\0"), rest[HEADER_SIZE:]
    size = open_header(header).body_size
    unseal(header, body[:size], engine.crypto.derive_keys(PASSWORD, salt).encryption, salt)
    raise AssertionError("This would have to be a forged message.")


TARGETS: dict[str, Callable[[bytes], None]] = {
    target.__name__: target for target in (jpeg, png, picture, hidden, detector, leak, payload)
}


def run(name: str, data: bytes) -> None:
    """Try one input. Refusals are fine; everything else is reported."""
    with contextlib.suppress(StegError):
        TARGETS[name](data)


def seeds(name: str) -> Iterable[bytes]:
    """Return valid inputs to start from. The fuzzer changes them bit by bit."""
    if name == "payload":
        keys, salt = engine.crypto.derive_keys("another password", bytes(16)), bytes(16)
        return [salt + b"".join(seal(b"hello", keys.encryption, salt))]
    small = scene(40, 24)
    images = [
        jpeg_bytes(small),
        jpeg_bytes(small, 30, progressive=True),
        jpeg_bytes(small.convert("L"), 95),
        jpeg_bytes(small, subsampling=0, restart_marker_blocks=2, comment=b"hello"),
        *(png_bytes(small.convert(mode)) for mode in ("1", "L", "P", "RGB", "RGBA", "LA")),
    ]
    if name in ("hidden", "detector"):
        images += [embed(jpeg_bytes(scene()), b"hi", PASSWORD, mode) for mode in Mode]
        images.append(embed(png_bytes(small), b"hi", PASSWORD))
    if name in ("picture", "leak"):
        buffer = io.BytesIO()
        small.save(buffer, "WEBP")
        images.append(buffer.getvalue())
    wanted = {"jpeg": b"\xff\xd8", "png": b"\x89PNG"}.get(name, b"")
    return [image for image in images if image.startswith(wanted)]


def _with_valid_checksums(data: bytes) -> bytes:
    try:
        return png_from_chunks(png_chunks(data))
    except (struct.error, IndexError):
        return data
