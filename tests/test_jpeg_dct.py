import io

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.typing import NDArray
from PIL import Image

from engine.carriers.base import Carrier
from engine.carriers.jpeg_dct import AdaptiveCarrier, JstegCarrier, QimCarrier
from engine.carriers.jpeg_file import JpegImage
from tests.jpegs import document, jpeg_bytes, pixels_of, recompress, scene


def fill(carrier: Carrier) -> NDArray[np.uint8]:
    """Write a random bit into every slot and return the bits."""
    bits = np.random.default_rng(0).integers(0, 2, carrier.n_slots, dtype=np.uint8)
    carrier.write(np.arange(carrier.n_slots), bits)
    return bits


def error_rate(jpeg: bytes, bits: NDArray[np.uint8]) -> float:
    carrier = QimCarrier(JpegImage.from_bytes(jpeg))
    values = carrier.read(np.arange(carrier.n_slots))
    return float(np.mean((values > 0.5) != bits))


# JSteg-style: last bits of coefficients.


@settings(max_examples=30, deadline=None)
@given(
    mode=st.sampled_from(["L", "RGB"]),
    quality=st.integers(5, 100),
    subsampling=st.sampled_from(["4:4:4", "4:2:2", "4:2:0"]),
    seed=st.integers(0, 1000),
)
def test_jsteg_finds_the_same_slots_and_bits_after_saving(
    mode: str, quality: int, subsampling: str, seed: int
) -> None:
    options = {"subsampling": subsampling} if mode == "RGB" else {}
    jpeg = jpeg_bytes(scene(70, 50, mode, seed), quality, **options)
    carrier = JstegCarrier(JpegImage.from_bytes(jpeg))
    bits = fill(carrier)

    saved = JstegCarrier(JpegImage.from_bytes(carrier.to_bytes()))

    assert saved.n_slots == carrier.n_slots
    assert np.array_equal(saved.read(np.arange(saved.n_slots)), bits)


def test_jsteg_leaves_zeros_ones_and_block_averages_alone() -> None:
    jpeg = jpeg_bytes(scene())
    before = JpegImage.from_bytes(jpeg)
    carrier = JstegCarrier(JpegImage.from_bytes(jpeg))
    fill(carrier)

    after = JpegImage.from_bytes(carrier.to_bytes())

    for old, new in zip(before.components, after.components, strict=True):
        changed = old != new
        assert changed.any()
        assert not changed[(old == 0) | (old == 1)].any()
        assert not changed[:, :, 0, 0].any()
        assert np.abs(old - new).max() == 1


def test_jsteg_never_creates_a_value_that_cannot_be_saved() -> None:
    image = JpegImage.from_bytes(jpeg_bytes(scene(64, 64)))
    image.components[0][0, 0, 1, 1:5] = [1023, 1022, -1022, -1023]
    carrier = JstegCarrier(image)
    carrier.write(np.arange(carrier.n_slots), np.zeros(carrier.n_slots, dtype=np.uint8))

    saved = JpegImage.from_bytes(carrier.to_bytes())

    assert saved.components[0][0, 0, 1, 1:5].tolist() == [1022, 1022, -1022, -1023]


# Adaptive: last bits again, but with a price for every change.


def half_flat(quality: int = 90) -> JpegImage:
    """A picture whose left half is one even colour and whose right half is busy."""
    picture = scene(320, 160)
    picture.paste((90, 120, 160), (0, 0, 160, 160))
    return JpegImage.from_bytes(jpeg_bytes(picture, quality))


@pytest.mark.parametrize("mode", ["L", "RGB"])
def test_adaptive_finds_the_same_slots_and_bits_after_saving(mode: str) -> None:
    carrier = AdaptiveCarrier(JpegImage.from_bytes(jpeg_bytes(scene(70, 50, mode))))
    bits = fill(carrier)

    saved = AdaptiveCarrier(JpegImage.from_bytes(carrier.to_bytes()))

    assert saved.n_slots == carrier.n_slots == 9 * 7 * 63  # All but one value of every block.
    assert np.array_equal(saved.read(np.arange(saved.n_slots)), bits)


def test_adaptive_changes_brightness_by_one_step_up_or_down() -> None:
    jpeg = jpeg_bytes(scene())
    before = JpegImage.from_bytes(jpeg)
    carrier = AdaptiveCarrier(JpegImage.from_bytes(jpeg))
    fill(carrier)

    after = JpegImage.from_bytes(carrier.to_bytes())

    change = after.components[0].astype(int) - before.components[0]
    assert set(np.unique(change)) == {-1, 0, 1}
    assert np.mean(change[change != 0] > 0) == pytest.approx(0.5, abs=0.02)
    assert not change[:, :, 0, 0].any()
    assert np.array_equal(after.components[1], before.components[1])
    assert np.array_equal(after.components[2], before.components[2])


def test_adaptive_never_creates_a_value_that_cannot_be_saved() -> None:
    image = JpegImage.from_bytes(jpeg_bytes(scene(64, 64)))
    image.components[0][0, 0, 1, 1:3] = [1023, -1023]
    carrier = AdaptiveCarrier(image)
    carrier.write(np.arange(carrier.n_slots), np.zeros(carrier.n_slots, dtype=np.uint8))

    saved = JpegImage.from_bytes(carrier.to_bytes())

    assert saved.components[0][0, 0, 1, 1:3].tolist() == [1022, -1022]


def test_changes_cost_more_in_flat_areas_than_in_busy_ones() -> None:
    carrier = AdaptiveCarrier(half_flat())
    costs = carrier.costs(np.arange(carrier.n_slots)).reshape(20, 40, 63)

    assert np.isfinite(costs).all()
    assert costs[:, :19].min() > 100 * np.median(costs[:, 21:])


def test_changes_cost_more_where_a_step_is_larger() -> None:
    image = half_flat()
    carrier = AdaptiveCarrier(image)

    costs = carrier.costs(np.arange(63))

    steps = image.luma_steps.reshape(-1)[1:]
    assert np.allclose(costs / costs[0], steps / steps[0])


def test_adaptive_budget_depends_on_how_busy_the_picture_is() -> None:
    flat = JpegImage.from_bytes(jpeg_bytes(Image.new("RGB", (320, 160), "grey")))
    busy = JpegImage.from_bytes(jpeg_bytes(scene(320, 160)))

    assert AdaptiveCarrier(flat).budget == 0
    assert 0 < AdaptiveCarrier(half_flat()).budget < AdaptiveCarrier(busy).budget


def test_other_carriers_allow_every_slot_at_the_same_price() -> None:
    carrier = JstegCarrier(JpegImage.from_bytes(jpeg_bytes(scene())))

    assert carrier.budget == carrier.n_slots
    assert carrier.costs(np.arange(5)).tolist() == [1, 1, 1, 1, 1]


# QIM: coefficients pushed into even or odd multiples of a wide step.


@pytest.mark.parametrize("size", [(320, 280), (333, 217), (17, 9)])
def test_qim_offers_six_slots_per_complete_block(size: tuple[int, int]) -> None:
    carrier = QimCarrier(JpegImage.from_bytes(jpeg_bytes(scene(*size))))

    assert carrier.n_slots == (size[0] // 8) * (size[1] // 8) * 6


@pytest.mark.parametrize("cover_quality", [100, 90, 75, 65, 40, 20])
def test_qim_bits_are_unmistakable_right_after_saving(cover_quality: int) -> None:
    carrier = QimCarrier(JpegImage.from_bytes(jpeg_bytes(scene(), cover_quality)))
    bits = fill(carrier)

    saved = QimCarrier(JpegImage.from_bytes(carrier.to_bytes()))

    assert np.abs(saved.read(np.arange(saved.n_slots)) - bits).max() < 0.05


@pytest.mark.parametrize("cover_quality", [90, 75, 65, 40])
@pytest.mark.parametrize("quality", [95, 85, 75, 60, 50])
def test_qim_survives_recompression(cover_quality: int, quality: int) -> None:
    carrier = QimCarrier(JpegImage.from_bytes(jpeg_bytes(scene(), cover_quality)))
    bits = fill(carrier)

    assert error_rate(recompress(carrier.to_bytes(), quality), bits) < 0.02


@pytest.mark.parametrize(
    "picture",
    [document(), Image.new("RGB", (320, 280), "white"), Image.new("L", (320, 280), "black")],
    ids=["document", "white", "black"],
)
def test_qim_works_where_pixels_cannot_get_any_brighter_or_darker(picture: Image.Image) -> None:
    carrier = QimCarrier(JpegImage.from_bytes(jpeg_bytes(picture)))
    bits = fill(carrier)

    assert error_rate(recompress(carrier.to_bytes(), 75), bits) < 0.1


def test_qim_changes_are_hard_to_see() -> None:
    jpeg = jpeg_bytes(scene())
    carrier = QimCarrier(JpegImage.from_bytes(jpeg))
    fill(carrier)

    difference = pixels_of(jpeg) - pixels_of(carrier.to_bytes())

    assert 10 * np.log10(255**2 / np.mean(difference**2)) > 39


def test_qim_only_touches_blocks_it_writes_to() -> None:
    jpeg = jpeg_bytes(Image.new("RGB", (320, 280), "white"))
    carrier = QimCarrier(JpegImage.from_bytes(jpeg))
    carrier.write(np.array([6 * 41 + 2]), np.array([1], dtype=np.uint8))  # Row 1, column 1.

    difference = pixels_of(jpeg) - pixels_of(carrier.to_bytes())

    assert difference[8:16, 8:16].any()
    difference[8:16, 8:16] = 0
    assert not difference.any()
    with Image.open(io.BytesIO(carrier.to_bytes())) as image:
        assert image.size == (320, 280)


def test_qim_handles_colours_sampled_more_finely_than_brightness() -> None:
    jpeg = jpeg_bytes(scene(64, 64), subsampling="4:4:4")
    blue_sampling = jpeg.index(b"\xff\xc0") + 14
    unusual = jpeg[:blue_sampling] + b"\x22" + jpeg[blue_sampling + 1 :]

    assert QimCarrier(JpegImage.from_bytes(unusual)).n_slots == 4 * 4 * 6
