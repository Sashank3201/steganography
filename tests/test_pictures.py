import contextlib
import io
import struct
from collections.abc import Callable

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from PIL import Image

from engine.carriers.base import MAX_PIXELS
from engine.errors import CarrierError
from engine.pictures import Description, brightness, describe
from tests.images import noise_png, png_bytes, png_chunks, png_from_chunks
from tests.jpegs import jpeg_bytes, scene


def webp_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "WEBP")
    return buffer.getvalue()


ENCODERS: dict[str, Callable[[Image.Image], bytes]] = {
    "JPEG": jpeg_bytes,
    "PNG": png_bytes,
    "WEBP": webp_bytes,
}


@pytest.mark.parametrize("name", ENCODERS)
def test_the_kind_and_size_of_an_image_are_recognised(name: str) -> None:
    data = ENCODERS[name](scene(120, 90))

    assert describe(data) == Description(name, 120, 90)


@pytest.mark.parametrize("name", ENCODERS)
def test_every_format_gives_the_same_brightness(name: str) -> None:
    picture = scene(120, 90)

    values = brightness(ENCODERS[name](picture))

    difference = values - np.asarray(picture.convert("L"))
    assert values.shape == (90, 120)
    assert abs(difference.mean()) < 0.5
    assert np.abs(difference).mean() < 4  # Two of the formats lose some detail.


def test_greyscale_images_have_a_brightness_too() -> None:
    picture = scene(64, 48, "L")

    assert (brightness(png_bytes(picture)) == np.asarray(picture)).all()
    assert np.abs(brightness(jpeg_bytes(picture)) - np.asarray(picture)).mean() < 4


def too_large() -> bytes:
    chunks = png_chunks(noise_png(8, 8))
    header = struct.pack(">II", MAX_PIXELS // 1000 + 1, 1000) + chunks[0][1][8:]
    return png_from_chunks([(b"IHDR", header), *chunks[1:]])


def enormous() -> bytes:
    chunks = png_chunks(noise_png(8, 8))
    header = struct.pack(">II", 2**30, 2**30) + chunks[0][1][8:]
    return png_from_chunks([(b"IHDR", header), *chunks[1:]])


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "Only JPEG, PNG and WebP"),
        (b"<svg></svg>", "Only JPEG, PNG and WebP"),
        (b"GIF89a" + bytes(100), "Only JPEG, PNG and WebP"),
        (too_large(), "too large"),
        (enormous(), "too large"),
    ],
)
def test_unsuitable_files_are_refused(data: bytes, message: str) -> None:
    with pytest.raises(CarrierError, match=message):
        describe(data)
    with pytest.raises(CarrierError, match=message):
        brightness(data)


@pytest.mark.parametrize("name", ENCODERS)
def test_incomplete_files_are_refused(name: str) -> None:
    data = ENCODERS[name](scene(120, 90))

    with pytest.raises(CarrierError):
        brightness(data[: len(data) // 2])


@pytest.mark.parametrize("name", ENCODERS)
@given(data=st.data())
def test_damaged_files_never_crash(name: str, data: st.DataObject) -> None:
    image = bytearray(ENCODERS[name](scene(40, 30)))
    for _ in range(data.draw(st.integers(1, 5))):
        image[data.draw(st.integers(0, len(image) - 1))] = data.draw(st.integers(0, 255))

    for look in (describe, brightness):
        with contextlib.suppress(CarrierError):
            look(bytes(image))
