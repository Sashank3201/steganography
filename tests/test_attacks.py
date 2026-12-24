import io

import numpy as np
import pytest
from PIL import Image

from benchmarks.attacks import (
    Attack,
    brightness,
    contrast,
    crop,
    noise,
    recompress,
    resize,
)
from benchmarks.tracing import LEAKS
from engine.stego import Mode, embed, extract
from tests.jpegs import jpeg_bytes, scene

PASSWORD = "correct horse battery"


def opened(jpeg: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(jpeg))
    image.load()
    return image


def average(image: Image.Image) -> float:
    return float(np.asarray(image).mean())


@pytest.mark.parametrize("attack", LEAKS, ids=str)
def test_every_attack_returns_a_changed_jpeg(attack: Attack) -> None:
    original = jpeg_bytes(scene())

    attacked = attack(original)

    assert opened(attacked).format == "JPEG"
    assert attacked != original


def test_attacks_do_what_their_names_say() -> None:
    jpeg = jpeg_bytes(scene(400, 300))
    picture = np.asarray(opened(jpeg)).astype(float)

    assert opened(resize(50)(jpeg)).size == (200, 150)
    assert opened(crop(10)(jpeg)).size == (360, 270)
    # Saving as JPEG smooths out much of the noise in the colours, so look at a grey picture.
    grey = jpeg_bytes(scene(400, 300, "L"))
    added = np.asarray(opened(noise(5)(grey))).astype(float) - np.asarray(opened(grey))
    assert np.std(added) == pytest.approx(5, abs=1)
    assert average(opened(brightness(+10)(jpeg))) == pytest.approx(picture.mean() * 1.1, rel=0.01)
    assert np.asarray(opened(contrast(-20)(jpeg))).std() == pytest.approx(
        picture.std() * 0.8, rel=0.03
    )
    assert len(recompress(30)(jpeg)) < len(recompress(80)(jpeg))


@pytest.mark.parametrize(
    "attack",
    [recompress(50), noise(3), brightness(+10), brightness(-10), contrast(+10), contrast(-10)],
    ids=str,
)
def test_robust_message_survives(attack: Attack) -> None:
    stego = embed(jpeg_bytes(scene()), b"still here", PASSWORD, Mode.ROBUST)

    assert extract(attack(stego), PASSWORD) == b"still here"
