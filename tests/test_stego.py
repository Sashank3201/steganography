from pathlib import Path

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from engine.carriers.jpeg_file import JpegImage
from engine.errors import CapacityError, CarrierError, DamagedMessageError, NoMessageError
from engine.stego import Mode, capacity, embed, extract
from tests.images import noise_png
from tests.jpegs import document, jpeg_bytes, pixels_of, recompress, scene

PASSWORD = "correct horse battery"
MESSAGE = "Meet at the usual place \N{EM DASH} 9pm".encode()
DATA = Path(__file__).parent / "data"

modes = pytest.mark.parametrize("mode", list(Mode))


@settings(max_examples=15, deadline=None)
@given(
    mode=st.sampled_from(Mode),
    colour=st.sampled_from(["L", "RGB"]),
    quality=st.integers(30, 98),
    seed=st.integers(0, 100),
    data=st.data(),
)
def test_any_message_that_fits_comes_back(
    mode: Mode, colour: str, quality: int, seed: int, data: st.DataObject
) -> None:
    cover = jpeg_bytes(scene(300, 260, colour, seed), quality)
    assume(capacity(cover)[mode] > 0)  # Heavily compressed pictures have no room for secrets.
    message = data.draw(st.binary(max_size=capacity(cover)[mode]))

    assert extract(embed(cover, message, PASSWORD, mode), PASSWORD) == message


@modes
def test_message_of_exactly_the_capacity_fits(mode: Mode) -> None:
    cover = jpeg_bytes(scene())
    message = b"x" * capacity(cover)[mode]

    assert extract(embed(cover, message, PASSWORD, mode), PASSWORD) == message
    with pytest.raises(CapacityError, match=rf"{len(message) + 1} bytes.*{len(message)} bytes"):
        embed(cover, message + b"x", PASSWORD, mode)


# The promise of robust mode, and the reason it exists.


@pytest.mark.parametrize("quality", [95, 85, 75, 60, 50])
@pytest.mark.parametrize(
    "cover",
    [
        jpeg_bytes(scene()),
        jpeg_bytes(scene(), quality=60),
        jpeg_bytes(scene(mode="L"), progressive=True),
        jpeg_bytes(document()),
    ],
    ids=["photo", "low quality photo", "greyscale photo", "document"],
)
def test_robust_message_survives_recompression(cover: bytes, quality: int) -> None:
    stego = embed(cover, MESSAGE, PASSWORD, Mode.ROBUST)

    assert extract(recompress(stego, quality), PASSWORD) == MESSAGE


def test_robust_message_survives_several_generations() -> None:
    copy = embed(jpeg_bytes(scene()), MESSAGE, PASSWORD, Mode.ROBUST)

    for quality in (90, 70, 85, 60, 75):
        copy = recompress(copy, quality)

    assert extract(copy, PASSWORD) == MESSAGE


@pytest.mark.parametrize("mode", [Mode.SECRET, Mode.PLAIN])
def test_other_messages_do_not_survive_recompression(mode: Mode) -> None:
    stego = embed(jpeg_bytes(scene()), MESSAGE, PASSWORD, mode)

    with pytest.raises(NoMessageError):
        extract(recompress(stego, 75), PASSWORD)


def test_secret_message_stays_out_of_empty_areas() -> None:
    picture = scene(480, 320)
    picture.paste((90, 120, 160), (0, 0, 240, 320))  # Half of it is even sky.
    cover = jpeg_bytes(picture)
    message = b"x" * capacity(cover)[Mode.SECRET]

    changed = pixels_of(cover) != pixels_of(embed(cover, message, PASSWORD, Mode.SECRET))

    assert changed[:, 256:].any()
    assert not changed[:, :232].any()


def test_image_that_cannot_keep_the_promise_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("engine.stego.PROMISED_QUALITY", 5)

    with pytest.raises(CarrierError, match="survive"):
        embed(jpeg_bytes(scene()), MESSAGE, PASSWORD, Mode.ROBUST)


# Everything that can go wrong.


@modes
def test_wrong_password_finds_nothing(mode: Mode) -> None:
    stego = embed(jpeg_bytes(scene()), MESSAGE, PASSWORD, mode)

    with pytest.raises(NoMessageError):
        extract(stego, "incorrect horse battery")


@pytest.mark.parametrize("size", [(320, 280), (8, 8), (5, 5)])
def test_clean_image_has_no_message(size: tuple[int, int]) -> None:
    with pytest.raises(NoMessageError):
        extract(jpeg_bytes(scene(*size)), PASSWORD)


@modes
def test_tiny_image_has_no_capacity(mode: Mode) -> None:
    cover = jpeg_bytes(scene(16, 16))

    assert capacity(cover)[mode] == 0
    with pytest.raises(CapacityError, match="too small"):
        embed(cover, b"", PASSWORD, mode)


@pytest.mark.parametrize("mode", [Mode.ROBUST, Mode.PLAIN])
def test_some_modes_need_a_jpeg(mode: Mode) -> None:
    assert list(capacity(noise_png())) == [Mode.SECRET]
    with pytest.raises(CarrierError, match=f"{mode.capitalize()} mode needs a JPEG"):
        embed(noise_png(), MESSAGE, PASSWORD, mode)


def test_robust_message_with_a_ruined_body_is_reported_as_damaged() -> None:
    # A long message leaves room for few copies, so noise ruins it before the short header.
    cover = jpeg_bytes(scene())
    stego = embed(cover, b"x" * capacity(cover)[Mode.ROBUST], PASSWORD, Mode.ROBUST)
    image = JpegImage.from_bytes(stego)
    random = np.random.default_rng(3)
    luma = image.components[0]
    noise = np.round(random.normal(0, 4.2, luma.shape) / image.luma_steps).astype(np.int16)
    noise[:, :, 0, 0] = 0
    luma += noise

    with pytest.raises(DamagedMessageError):
        extract(image.to_bytes(), PASSWORD)


# Format stability: messages hidden by an older release must stay readable.


@modes
def test_message_hidden_by_version_1_is_still_readable(mode: Mode) -> None:
    assert extract((DATA / f"jpeg_{mode}_v1.jpg").read_bytes(), PASSWORD) == MESSAGE


@modes
def test_fixed_randomness_gives_the_recorded_image(
    mode: Mode, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("os.urandom", lambda size: bytes(range(size)))

    stego = embed((DATA / "cover.jpg").read_bytes(), MESSAGE, PASSWORD, mode)

    assert stego == (DATA / f"jpeg_{mode}_v1.jpg").read_bytes()


def test_robust_changes_stay_above_40_decibels_for_a_short_message() -> None:
    cover = jpeg_bytes(scene(640, 480))

    difference = pixels_of(cover) - pixels_of(embed(cover, MESSAGE, PASSWORD, Mode.ROBUST))

    assert 10 * np.log10(255**2 / np.mean(difference**2)) > 40
