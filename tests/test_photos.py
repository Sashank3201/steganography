from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from benchmarks.photos import HEIGHT, WIDTH, at_original_size, halved, is_suitable
from tests.jpegs import jpeg_bytes, scene


def saved(folder: Path, picture: Image.Image) -> Path:
    path = folder / "photo.jpg"
    path.write_bytes(jpeg_bytes(picture, 95))
    return path


def difference(first: Image.Image, second: Image.Image) -> float:
    return float(np.abs(np.asarray(first).astype(int) - np.asarray(second)).mean())


def test_photo_is_halved_and_cropped_from_the_middle(tmp_path: Path) -> None:
    picture = scene(1100, 800)

    prepared = halved(saved(tmp_path, picture))

    assert prepared.size == (WIDTH, HEIGHT) == (512, 320)
    assert difference(prepared, picture.resize((550, 400)).crop((19, 40, 531, 360))) < 5


def test_photo_at_original_size_is_not_changed(tmp_path: Path) -> None:
    path = saved(tmp_path, scene(1100, 800))

    prepared = at_original_size(path)

    assert prepared.size == (WIDTH, HEIGHT)
    with Image.open(path) as photo:
        assert difference(prepared, photo.crop((294, 240, 806, 560))) == 0


def test_portrait_photo_is_turned_to_the_same_shape(tmp_path: Path) -> None:
    path = saved(tmp_path, scene(800, 1100))

    assert halved(path).size == at_original_size(path).size == (WIDTH, HEIGHT)


@pytest.mark.parametrize(
    ("picture", "suitable"),
    [
        (scene(1024, 640), True),
        (scene(640, 1024), True),
        (scene(1000, 800), False),
        (scene(1100, 600), False),
        (scene(1100, 800, "L"), False),
    ],
    ids=["just enough", "portrait", "too short", "too low", "greyscale"],
)
def test_only_large_colour_photos_are_suitable(
    tmp_path: Path, picture: Image.Image, suitable: bool
) -> None:
    assert is_suitable(saved(tmp_path, picture)) == suitable
