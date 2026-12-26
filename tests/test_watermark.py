"""Marked copies, and finding out whose copy a leak was made from."""

import io
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image, ImageDraw, ImageOps

from benchmarks.attacks import Attack, brightness, contrast, crop, noise, recompress, resize
from benchmarks.pages import page
from engine.errors import CarrierError, UnmarkableError
from engine.watermark.alignment import lay_over
from engine.watermark.marks import Original
from engine.watermark.tracing import MAX_FALSE_MATCH, check_copy, trace
from tests.images import noise_png, png_bytes
from tests.jpegs import document, jpeg_bytes, landscape, pixels_of

KEY = bytes(range(32))
RECIPIENTS = [11, 22, 33, 44, 2**64 - 1]
LEAKER = 33

JPEG = Original(jpeg_bytes(landscape()))
PNG = Original(png_bytes(landscape(seed=1)))


def opened(image: bytes) -> Image.Image:
    return Image.open(io.BytesIO(image)).convert("RGB")


def psnr(before: bytes, after: bytes) -> float:
    return float(10 * np.log10(255**2 / np.mean((pixels_of(before) - pixels_of(after)) ** 2)))


def leaker(original: Original, leak: bytes) -> list[int]:
    return [match.mark_id for match in trace(original, leak, KEY, RECIPIENTS).matches]


@pytest.mark.parametrize("original", [JPEG, PNG], ids=["jpeg", "png"])
def test_every_copy_is_traced_to_its_own_recipient(original: Original) -> None:
    for recipient in RECIPIENTS:
        result = trace(original, original.copy(KEY, recipient), KEY, RECIPIENTS)

        assert [match.mark_id for match in result.matches] == [recipient]
        assert result.matches[0].strength == pytest.approx(1, abs=0.1)
        assert result.matches[0].false_match_probability <= MAX_FALSE_MATCH
        assert abs(result.scores[1].strength) < 0.1
        assert result.visible == 1


@pytest.mark.parametrize("original", [JPEG, PNG], ids=["jpeg", "png"])
def test_copies_look_like_the_original(original: Original) -> None:
    copy = original.copy(KEY, LEAKER)

    assert opened(copy).size == opened(original.data).size
    assert opened(copy).format == opened(original.data).format
    assert psnr(original.data, copy) > 45


def test_the_same_recipient_always_gets_the_same_copy() -> None:
    assert JPEG.copy(KEY, LEAKER) == Original(JPEG.data).copy(KEY, LEAKER)
    assert JPEG.copy(KEY, LEAKER) != JPEG.copy(KEY, LEAKER + 1)
    assert JPEG.copy(KEY, LEAKER) != JPEG.copy(bytes(32), LEAKER)


ATTACKS: list[Attack] = [
    recompress(50),
    recompress(30),
    resize(75),
    resize(50),
    resize(200),
    crop(10),
    crop(30),
    noise(6),
    brightness(+20),
    brightness(-20),
    contrast(+20),
    contrast(-20),
]


@pytest.mark.parametrize("attack", ATTACKS, ids=str)
def test_the_leaker_is_found_after(attack: Attack) -> None:
    assert leaker(JPEG, attack(JPEG.copy(KEY, LEAKER))) == [LEAKER]
    assert leaker(PNG, attack(jpeg_bytes(opened(PNG.copy(KEY, LEAKER))))) == [LEAKER]


def cropped_and_recompressed(image: Image.Image) -> bytes:
    return jpeg_bytes(image.crop((60, 40, 420, 330)), 75)


def screenshot(image: Image.Image) -> bytes:
    """The picture somewhere on a screen, between menus and other windows."""
    screen = Image.new("RGB", (900, 700), (240, 240, 245))
    draw = ImageDraw.Draw(screen)
    for line in range(12):
        draw.text((20 + line * 70, 12), f"Menu {line}", fill="black")
    screen.paste(image.resize((576, 432), Image.Resampling.BILINEAR), (190, 120))
    return png_bytes(screen)


def turned_slightly(image: Image.Image) -> bytes:
    return jpeg_bytes(image.rotate(3, Image.Resampling.BICUBIC, expand=True), 85)


def turned_on_its_side(image: Image.Image) -> bytes:
    return png_bytes(image.transpose(Image.Transpose.ROTATE_90))


def mirrored(image: Image.Image) -> bytes:
    return jpeg_bytes(ImageOps.mirror(image))


def without_colour(image: Image.Image) -> bytes:
    return jpeg_bytes(image.convert("L"))


def as_webp(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=60)
    return buffer.getvalue()


def partly_covered(image: Image.Image) -> bytes:
    draw = ImageDraw.Draw(image)
    draw.rectangle((100, 100, 260, 200), fill="black")
    draw.text((20, 300), "SECRET LEAK " * 6, fill="red")
    return jpeg_bytes(image)


@pytest.mark.parametrize(
    "edit",
    [
        cropped_and_recompressed,
        screenshot,
        turned_slightly,
        turned_on_its_side,
        mirrored,
        without_colour,
        as_webp,
        partly_covered,
    ],
)
def test_the_leaker_is_found_when(edit: Callable[[Image.Image], bytes]) -> None:
    assert leaker(JPEG, edit(opened(JPEG.copy(KEY, LEAKER)))) == [LEAKER]


def test_a_cropped_leak_shows_how_much_of_the_original_it_contains() -> None:
    leak = png_bytes(opened(JPEG.copy(KEY, LEAKER)).crop((0, 0, 240, 360)))

    assert trace(JPEG, leak, KEY, RECIPIENTS).visible == pytest.approx(0.5, abs=0.03)


@pytest.mark.parametrize("kind", ["jpeg", "png"])
def test_a_page_of_text_can_be_traced(kind: str) -> None:
    page = document(800, 600)
    original = Original(jpeg_bytes(page) if kind == "jpeg" else png_bytes(page))
    copy = original.copy(KEY, LEAKER)

    assert psnr(original.data, copy) > 45
    assert leaker(original, recompress(60)(jpeg_bytes(opened(copy)))) == [LEAKER]


def test_the_evidence_shows_which_part_of_the_original_leaked() -> None:
    copy = opened(PNG.copy(KEY, LEAKER))
    width, height = copy.size
    ImageDraw.Draw(copy).rectangle((0, 0, width // 2, height), fill="black")

    evidence = trace(PNG, recompress(80)(png_bytes(copy)), KEY, RECIPIENTS).evidence

    assert evidence.min() >= 0
    assert evidence.max() <= 1
    columns = evidence.shape[1]
    assert evidence[:, : columns // 2 - 1].mean() < 0.01
    assert evidence[:, columns // 2 + 1 :].mean() > 0.5


def test_the_evidence_of_several_leakers_adds_up() -> None:
    leak = png_bytes(
        Image.blend(opened(PNG.copy(KEY, LEAKER)), opened(PNG.copy(KEY, RECIPIENTS[0])), 0.5)
    )

    result = trace(PNG, leak, KEY, RECIPIENTS)

    assert {match.mark_id for match in result.matches} == {LEAKER, RECIPIENTS[0]}
    assert result.evidence.mean() > 0.5


def test_without_a_match_there_is_no_evidence() -> None:
    result = trace(PNG, PNG.data, KEY, RECIPIENTS)

    assert result.matches == []
    assert result.evidence.max() == 0


@pytest.mark.parametrize(
    ("size", "shape"),
    [((1600, 800), (12, 24)), ((640, 320), (10, 20)), ((320, 640), (20, 10)), ((96, 64), (2, 3))],
)
def test_the_evidence_is_a_coarse_grid(size: tuple[int, int], shape: tuple[int, int]) -> None:
    original = Original(png_bytes(landscape(*size)))

    assert trace(original, original.data, KEY, RECIPIENTS).evidence.shape == shape


def test_a_page_is_found_even_if_it_is_a_small_part_of_a_large_screenshot() -> None:
    """If the whole screen was made too small before looking at it, the page would get lost."""
    original = Original(jpeg_bytes(page(20)))
    shown = opened(original.copy(KEY, LEAKER)).resize((486, 648), Image.Resampling.BILINEAR)
    screen = Image.new("RGB", (3840, 2160), (236, 238, 241))
    draw = ImageDraw.Draw(screen)
    for row in range(60):
        draw.text(
            (60, 36 * row), f"Something else on line {row} " * 9, fill=(40, 42, 48), font_size=22
        )
    screen.paste(shown, (900, 300))

    assert leaker(original, jpeg_bytes(screen, quality=90)) == [LEAKER]


def test_empty_areas_stay_empty() -> None:
    page = document(800, 600)
    original = Original(png_bytes(page))

    before, after = pixels_of(original.data), pixels_of(original.copy(KEY, LEAKER))

    changed = (before != after).any(axis=2)
    assert changed.any()
    assert not changed[:, 600:].any()  # Nothing but white paper there.


@pytest.mark.parametrize("mode", ["L", "LA", "RGBA"])
def test_greyscale_and_transparent_pngs_can_be_marked(mode: str) -> None:
    picture = landscape().convert(mode)
    if "A" in mode:
        picture.putalpha(Image.linear_gradient("L").resize(picture.size))
    original = Original(png_bytes(picture))
    copy = original.copy(KEY, LEAKER)

    assert Image.open(io.BytesIO(copy)).mode == mode
    if "A" in mode:
        assert (pixels_of(copy)[:, :, -1] == pixels_of(original.data)[:, :, -1]).all()
    assert leaker(original, copy) == [LEAKER]


def test_a_greyscale_jpeg_can_be_marked() -> None:
    original = Original(jpeg_bytes(landscape().convert("L")))

    assert leaker(original, original.copy(KEY, LEAKER)) == [LEAKER]


@pytest.mark.parametrize(
    "innocent",
    [
        JPEG.data,
        jpeg_bytes(landscape(), 40),
        jpeg_bytes(landscape(seed=7)),
        JPEG.copy(b"the key of another campaign" + bytes(5), LEAKER),
        JPEG.copy(KEY, 55),
        noise_png(300, 200),
        png_bytes(Image.new("RGB", (480, 360), "white")),
        png_bytes(Image.new("RGB", (1, 1))),
        png_bytes(Image.new("RGB", (3000, 2))),
        png_bytes(opened(JPEG.data).crop((100, 100, 120, 120)).resize((400, 400))),
    ],
    ids=[
        "the original",
        "the original, recompressed",
        "another picture",
        "another campaign",
        "a recipient who is not on the list",
        "noise",
        "a white picture",
        "a single pixel",
        "a thin line",
        "a tiny part, enlarged",
    ],
)
def test_nobody_is_blamed_for(innocent: bytes) -> None:
    result = trace(JPEG, innocent, KEY, RECIPIENTS)

    assert result.matches == []
    assert result.scores[0].false_match_probability > 0.001


def test_innocent_recipients_match_no_better_than_promised() -> None:
    leak = JPEG.copy(KEY, LEAKER)
    crowd = list(range(100, 3100))

    result = trace(JPEG, leak, KEY, [LEAKER, *crowd])

    assert [match.mark_id for match in result.matches] == [LEAKER]
    # The stated probability is an upper limit, so at most this share may fall below any value.
    sigmas = np.array([score.sigmas for score in result.scores[1:]])
    for limit in (1.0, 2.0, 3.0):
        assert (sigmas > limit).mean() < np.exp(-(limit**2) / 2)


def blend(*copies: bytes) -> bytes:
    average = np.mean([pixels_of(copy) for copy in copies], axis=0)
    return jpeg_bytes(Image.fromarray(average.round().astype(np.uint8)))


def test_leakers_who_blend_their_copies_are_all_found() -> None:
    blended = blend(JPEG.copy(KEY, 11), JPEG.copy(KEY, 44))

    result = trace(JPEG, blended, KEY, RECIPIENTS)

    assert {match.mark_id for match in result.matches} == {11, 44}
    for match in result.matches:
        assert match.strength == pytest.approx(0.5, abs=0.1)


@settings(max_examples=40, deadline=None)  # Each example takes a while.
@given(
    key=st.binary(min_size=32, max_size=32),
    recipients=st.sets(st.integers(0, 2**64 - 1), min_size=1, max_size=20),
    data=st.data(),
)
def test_any_leaker_of_any_campaign_is_found(
    key: bytes, recipients: set[int], data: st.DataObject
) -> None:
    guilty = data.draw(st.sampled_from(sorted(recipients)))

    leak = recompress(75)(JPEG.copy(key, guilty))

    assert [m.mark_id for m in trace(JPEG, leak, key, sorted(recipients)).matches] == [guilty]


def test_a_leak_is_lined_up_even_if_everything_in_it_is_on_one_line() -> None:
    """Points on a line do not show whether a picture was stretched or tilted."""
    picture = Image.new("L", (640, 200), 200)
    draw = ImageDraw.Draw(picture)
    for index in range(16):
        x, radius = 30 + index * 39, 6 + index * 5 % 13
        draw.ellipse((x - radius, 100 - radius, x + radius, 100 + radius), fill=index * 9)

    overlay = lay_over(
        Original(png_bytes(picture)), np.asarray(picture, np.float32)[:, 40:600].copy()
    )

    assert overlay.agreement > 0.98


def test_an_original_of_a_few_blocks_is_handled() -> None:
    original = Original(png_bytes(landscape(20, 20)))

    assert trace(original, original.copy(KEY, LEAKER), KEY, RECIPIENTS).matches == []


def test_a_copy_that_would_not_survive_is_refused() -> None:
    check_copy(JPEG, JPEG.copy(KEY, LEAKER), KEY, LEAKER)
    with pytest.raises(UnmarkableError, match="too small or too plain"):
        check_copy(JPEG, JPEG.copy(KEY, 11), KEY, LEAKER)
    with pytest.raises(UnmarkableError, match="visible"):
        check_copy(JPEG, brightness(+10)(JPEG.copy(KEY, LEAKER)), KEY, LEAKER)


@pytest.mark.parametrize(
    "picture",
    [Image.new("RGB", (400, 300), "white"), Image.new("RGB", (5, 5)), landscape(16, 16)],
    ids=["white", "tiny", "two by two blocks"],
)
def test_pictures_without_room_for_a_mark_are_refused(picture: Image.Image) -> None:
    for data in (png_bytes(picture), jpeg_bytes(picture)):
        original = Original(data)
        with pytest.raises(UnmarkableError):
            check_copy(original, original.copy(KEY, LEAKER), KEY, LEAKER)


def test_only_images_can_be_marked_or_traced() -> None:
    with pytest.raises(CarrierError):
        Original(b"not an image")
    with pytest.raises(CarrierError):
        Original(as_webp(landscape()))
    with pytest.raises(CarrierError):
        trace(JPEG, b"not an image", KEY, RECIPIENTS)


def test_copies_made_by_the_first_version_can_still_be_traced() -> None:
    """Changing how marks are made or read would make every existing campaign worthless."""
    folder = Path(__file__).parent / "data"
    original = Original((folder / "cover.jpg").read_bytes())

    result = trace(original, (folder / "marked_copy_v1.jpg").read_bytes(), KEY, RECIPIENTS)

    assert [match.mark_id for match in result.matches] == [LEAKER]
    assert result.matches[0].strength > 0.9
