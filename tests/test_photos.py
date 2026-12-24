import io

import numpy as np
import pytest
from PIL import Image

from benchmarks.photos import HEIGHT, WIDTH, prepare
from tests.jpegs import jpeg_bytes, scene


def test_photo_is_halved_and_cropped_from_the_middle() -> None:
    picture = scene(1100, 800)

    prepared = prepare(jpeg_bytes(picture, 95))

    assert prepared is not None
    assert prepared.size == (WIDTH, HEIGHT) == (512, 320)
    middle = picture.resize((550, 400)).crop((19, 40, 531, 360))
    difference = np.asarray(prepared).astype(int) - np.asarray(middle)
    assert np.abs(difference).mean() < 5


def test_portrait_photo_is_turned_to_the_same_shape() -> None:
    prepared = prepare(jpeg_bytes(scene(800, 1100), 95))

    assert prepared is not None
    assert prepared.size == (WIDTH, HEIGHT)


@pytest.mark.parametrize(
    "picture", [scene(1000, 800), scene(1100, 600), scene(1100, 800, "L")], ids=str
)
def test_unsuitable_photo_is_skipped(picture: Image.Image) -> None:
    assert prepare(jpeg_bytes(picture)) is None


def test_prepared_photo_is_an_ordinary_rgb_picture() -> None:
    prepared = prepare(jpeg_bytes(scene(1024, 640)))

    assert prepared is not None
    saved = io.BytesIO()
    prepared.save(saved, "PNG")
    assert Image.open(saved).mode == "RGB"
