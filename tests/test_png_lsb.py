import io
import struct
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image

from engine.carriers.png_lsb import PNG_SIGNATURE, PngCarrier
from engine.crypto import SlotPicker
from engine.errors import (
    CapacityError,
    CarrierError,
    DamagedMessageError,
    NoMessageError,
    UnsupportedVersionError,
    WeakPasswordError,
)
from engine.payload import OVERHEAD
from engine.stego import Mode, embed, extract
from engine.stego import capacity as capacities
from tests.images import CHANNELS, noise_png, pixels_of, png_bytes, png_chunks, png_from_chunks

PASSWORD = "correct horse battery"
MESSAGE = "Meet at the usual place \N{EM DASH} 9pm".encode()
FIXTURE = Path(__file__).parent / "data" / "png_lsb_v1.png"

modes = st.sampled_from(sorted(CHANNELS))


def capacity(png: bytes) -> int:
    return capacities(png)[Mode.SECRET]


@settings(max_examples=25, deadline=None)
@given(
    mode=modes,
    width=st.integers(24, 60),
    height=st.integers(24, 60),
    password=st.text(st.characters(codec="utf-8"), min_size=24, max_size=40),
    data=st.data(),
)
def test_any_message_that_fits_comes_back(
    mode: str, width: int, height: int, password: str, data: st.DataObject
) -> None:
    cover = noise_png(width, height, mode)
    message = data.draw(st.binary(max_size=capacity(cover)))

    assert extract(embed(cover, message, password), password) == message


@pytest.mark.parametrize("mode", sorted(CHANNELS))
def test_message_of_exactly_the_capacity_fits(mode: str) -> None:
    cover = noise_png(mode=mode)
    message = b"x" * capacity(cover)

    assert extract(embed(cover, message, PASSWORD), PASSWORD) == message


def test_message_over_capacity_is_rejected_with_both_sizes() -> None:
    cover = noise_png()
    limit = capacity(cover)

    with pytest.raises(CapacityError, match=rf"{limit + 1} bytes.*{limit} bytes"):
        embed(cover, b"x" * (limit + 1), PASSWORD)


@pytest.mark.parametrize(("mode", "colours"), [("L", 1), ("LA", 1), ("RGB", 3), ("RGBA", 3)])
def test_capacity_counts_one_bit_per_colour_value(mode: str, colours: int) -> None:
    assert capacity(noise_png(40, 30, mode)) == 40 * 30 * colours // 8 - OVERHEAD


def test_tiny_image_has_no_capacity() -> None:
    cover = noise_png(5, 5)

    assert capacity(cover) == 0
    with pytest.raises(CapacityError, match="too small"):
        embed(cover, b"", PASSWORD)


def test_embedding_only_touches_the_last_bit_of_colours() -> None:
    cover = noise_png(mode="RGBA")
    before = pixels_of(cover)

    after = pixels_of(embed(cover, b"x" * capacity(cover), PASSWORD))

    assert np.array_equal(before >> 1, after >> 1)
    assert np.array_equal(before[..., 3], after[..., 3])
    assert not np.array_equal(before, after)


def test_same_message_lands_in_different_places_each_time() -> None:
    cover = png_bytes(Image.new("L", (200, 200)))

    first, second = (pixels_of(embed(cover, MESSAGE, PASSWORD)) for _ in range(2))

    changed_in_both = np.count_nonzero(first & second)
    assert changed_in_both < np.count_nonzero(first) / 2


def test_wrong_password_finds_nothing() -> None:
    with pytest.raises(NoMessageError):
        extract(embed(noise_png(), MESSAGE, PASSWORD), "incorrect horse battery")


@pytest.mark.parametrize("size", [40, 5])
def test_clean_image_has_no_message(size: int) -> None:
    with pytest.raises(NoMessageError):
        extract(noise_png(size, size), PASSWORD)


def test_weak_password_is_rejected_when_embedding() -> None:
    with pytest.raises(WeakPasswordError):
        embed(noise_png(), MESSAGE, "short")


def test_changed_image_is_reported_as_damaged() -> None:
    cover = noise_png()
    stego = pixels_of(embed(cover, b"x" * capacity(cover), PASSWORD)).copy()
    outcomes = set()
    for row in range(20):  # A few of these hit the salt or header, which looks different.
        changed = stego.copy()
        changed[row, 0, 0] ^= 1
        with pytest.raises(
            (DamagedMessageError, NoMessageError, UnsupportedVersionError)
        ) as caught:
            extract(png_bytes(Image.fromarray(changed)), PASSWORD)
        outcomes.add(caught.type)

    assert DamagedMessageError in outcomes


def test_header_claiming_more_than_the_image_holds_is_damaged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def oversized_seal(message: bytes, key: bytes, salt: bytes) -> tuple[bytes, bytes]:
        return b"STEG\x01" + bytes(12) + b"\xff" * 4, message

    monkeypatch.setattr("engine.stego.seal", oversized_seal)
    stego = embed(noise_png(), MESSAGE, PASSWORD)

    with pytest.raises(DamagedMessageError):
        extract(stego, PASSWORD)


# Format stability: messages hidden by an older release must stay readable.


def test_message_hidden_by_version_1_is_still_readable() -> None:
    assert extract(FIXTURE.read_bytes(), PASSWORD) == MESSAGE


def test_fixed_randomness_gives_the_recorded_image(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("os.urandom", lambda size: bytes(range(size)))

    stego = embed(noise_png(24, 24), MESSAGE, PASSWORD)

    assert np.array_equal(pixels_of(stego), pixels_of(FIXTURE.read_bytes()))


# What the picture looks like, and what travels with it.


def test_colour_profile_resolution_and_exif_are_kept() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: losing it would display the picture sideways.
    with Image.open(io.BytesIO(noise_png())) as image:
        cover = png_bytes(image, icc_profile=b"profile", dpi=(144, 144), exif=exif)

    with Image.open(io.BytesIO(embed(cover, MESSAGE, PASSWORD))) as stego:
        stego.load()
        assert stego.info["icc_profile"] == b"profile"
        assert stego.info["dpi"] == pytest.approx((144, 144), abs=0.1)
        assert stego.getexif()[0x0112] == 6


def test_files_do_not_stand_out_by_their_compression() -> None:
    """The first two bytes of the pixels tell how hard a program tried. Nearly all use this."""
    png = embed(noise_png(64, 64), b"Hello", PASSWORD, Mode.SECRET)

    assert next(content for kind, content in png_chunks(png) if kind == b"IDAT")[:2] == b"\x78\x9c"


@pytest.mark.parametrize("transparent", [False, True])
def test_palette_image_keeps_its_look(transparent: bool) -> None:
    with Image.open(io.BytesIO(noise_png())) as image:
        palette_image = image.quantize(16)
    cover = png_bytes(palette_image, **({"transparency": 0} if transparent else {}))
    with Image.open(io.BytesIO(cover)) as image:
        before = np.asarray(image.convert("RGBA")).astype(int)

    stego = embed(cover, MESSAGE, PASSWORD)

    with Image.open(io.BytesIO(stego)) as image:
        after = np.asarray(image.convert("RGBA")).astype(int)
    assert np.abs(before - after).max() == 1
    assert np.array_equal(before[..., 3], after[..., 3])
    assert extract(stego, PASSWORD) == MESSAGE


def test_transparent_colour_of_an_rgb_image_stays_transparent() -> None:
    cover = png_bytes(Image.new("RGB", (40, 30), (10, 20, 30)), transparency=(10, 20, 30))

    with Image.open(io.BytesIO(embed(cover, MESSAGE, PASSWORD))) as stego:
        assert stego.convert("RGBA").getchannel("A").getextrema() == (0, 0)


def test_one_bit_image_round_trips() -> None:
    cover = png_bytes(Image.new("1", (60, 60)))

    assert extract(embed(cover, MESSAGE, PASSWORD), PASSWORD) == MESSAGE


# Files the engine must refuse.


def sixteen_bit_colour_png() -> bytes:
    header = struct.pack(">IIBBBBB", 2, 2, 16, 2, 0, 0, 0)
    chunks = png_chunks(noise_png())
    return png_from_chunks([(b"IHDR", header), *chunks[1:]])


def animated_png() -> bytes:
    frames = [Image.new("RGB", (40, 30), colour) for colour in ("red", "blue")]
    return png_bytes(frames[0], save_all=True, append_images=frames[1:])


def png_claiming_size(width: int, height: int) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return png_from_chunks([(b"IHDR", header), *png_chunks(noise_png())[1:]])


def palette_png_without_palette() -> bytes:
    with Image.open(io.BytesIO(noise_png())) as image:
        chunks = png_chunks(png_bytes(image.quantize(4)))
    return png_from_chunks([chunk for chunk in chunks if chunk[0] != b"PLTE"])


def png_with_empty_profile_after_pixels() -> bytes:
    chunks = png_chunks(noise_png())
    return png_from_chunks([*chunks[:-1], (b"iCCP", b""), chunks[-1]])


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"", "not a PNG or JPEG"),
        (b"hello", "not a PNG or JPEG"),
        (PNG_SIGNATURE, "damaged"),
        (noise_png()[:200], "damaged"),
        (palette_png_without_palette(), "damaged"),
        (png_with_empty_profile_after_pixels(), "damaged"),
        (sixteen_bit_colour_png(), "16-bit"),
        (animated_png(), "[Aa]nimated"),
        (png_claiming_size(8_000, 8_000), "pixels"),
        (png_claiming_size(10_000, 10_000), "pixels"),
        (png_claiming_size(60_000, 60_000), "pixels"),
    ],
    ids=[
        "empty",
        "text",
        "start only",
        "truncated",
        "no palette",
        "empty profile",
        "16-bit",
        "animated",
        "64MP",
        "100MP",
        "3600MP",
    ],
)
def test_unusable_file_is_refused(data: bytes, reason: str) -> None:
    with pytest.raises(CarrierError, match=reason):
        capacity(data)


@settings(max_examples=300, deadline=None)
@given(data=st.data())
def test_corrupted_png_never_crashes(data: st.DataObject) -> None:
    with Image.open(io.BytesIO(noise_png(8, 8))) as image:
        original = png_bytes(
            image.quantize(4), transparency=0, dpi=(72, 72), icc_profile=b"p", exif=b"Exif\0\0II"
        )
    chunks = png_chunks(original)
    for _ in range(data.draw(st.integers(1, 3))):
        index = data.draw(st.integers(0, len(chunks) - 1))
        kind, content = chunks[index]
        start = data.draw(st.integers(0, len(content)))
        end = data.draw(st.integers(start, min(len(content), start + 4)))
        chunks[index] = (kind, content[:start] + data.draw(st.binary(max_size=4)) + content[end:])

    try:
        carrier = PngCarrier.from_bytes(png_from_chunks(chunks))
    except CarrierError:
        return
    carrier.to_bytes()


@given(mode=modes, data=st.data())
def test_carrier_reads_back_what_it_wrote(mode: str, data: st.DataObject) -> None:
    carrier = PngCarrier.from_bytes(noise_png(8, 8, mode))
    count = data.draw(st.integers(0, carrier.n_slots))
    slots = SlotPicker(carrier.n_slots).take(bytes(32), count)
    bits = np.random.default_rng(1).integers(0, 2, count, dtype=np.uint8)

    carrier.write(slots, bits)

    assert np.array_equal(PngCarrier.from_bytes(carrier.to_bytes()).read(slots), bits)
