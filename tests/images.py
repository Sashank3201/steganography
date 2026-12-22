"""Builders for test images."""

import io
import struct
import zlib

import numpy as np
from numpy.typing import NDArray
from PIL import Image

CHANNELS = {"L": 1, "LA": 2, "RGB": 3, "RGBA": 4}


def png_bytes(image: Image.Image, **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", **options)
    return buffer.getvalue()


def noise_png(width: int = 40, height: int = 30, mode: str = "RGB", seed: int = 0) -> bytes:
    shape = (height, width, CHANNELS[mode])
    pixels = np.random.default_rng(seed).integers(0, 256, shape, dtype=np.uint8)
    return png_bytes(Image.fromarray(pixels[:, :, 0] if mode == "L" else pixels))


def pixels_of(png: bytes) -> NDArray[np.uint8]:
    with Image.open(io.BytesIO(png)) as image:
        return np.asarray(image)


def png_chunks(png: bytes) -> list[tuple[bytes, bytes]]:
    chunks, position = [], 8
    while position < len(png):
        (size,) = struct.unpack_from(">I", png, position)
        kind = png[position + 4 : position + 8]
        chunks.append((kind, png[position + 8 : position + 8 + size]))
        position += size + 12
    return chunks


def png_from_chunks(chunks: list[tuple[bytes, bytes]]) -> bytes:
    """Assemble a PNG with valid checksums, however broken the chunk contents are."""
    parts = [b"\x89PNG\r\n\x1a\n"]
    for kind, data in chunks:
        checksum = zlib.crc32(kind + data)
        parts.append(struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum))
    return b"".join(parts)
