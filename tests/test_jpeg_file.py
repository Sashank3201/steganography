import io
import re
import struct
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image

from engine.carriers.jpeg_file import JpegImage, check_jpeg
from engine.errors import CarrierError
from tests.images import noise_png
from tests.jpegs import jpeg_bytes, pixels_of, scene

FRAME = re.compile(rb"\xff[\xc0-\xc2]\x00.")


def rich_metadata() -> dict[str, Any]:
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: losing it would display the picture sideways.
    return {"exif": exif, "icc_profile": b"profile" * 50, "comment": b"hello", "dpi": (300, 300)}


def with_frame(jpeg: bytes, offset: int, value: bytes) -> bytes:
    """Overwrite part of the frame header: 0 precision, 1 height, 3 width, 5 component count."""
    found = FRAME.search(jpeg)
    assert found
    start = found.start() + 4 + offset
    return jpeg[:start] + value + jpeg[start + len(value) :]


def with_segments(jpeg: bytes, segments: list[tuple[int, bytes]], before: bytes = b"") -> bytes:
    """Insert segments at the start of the file, or right before a marker."""
    added = [struct.pack(">BBH", 0xFF, kind, len(body) + 2) + body for kind, body in segments]
    position = jpeg.index(before) if before else 2
    return jpeg[:position] + b"".join(added) + jpeg[position:]


def assert_same_coefficients(first: JpegImage, second: JpegImage) -> None:
    assert len(first.components) == len(second.components)
    for ours, theirs in zip(first.components, second.components, strict=True):
        assert np.array_equal(ours, theirs)


@pytest.mark.parametrize(
    "jpeg",
    [
        jpeg_bytes(scene()),
        jpeg_bytes(scene(), quality=40, subsampling="4:4:4"),
        jpeg_bytes(scene(333, 217), subsampling="4:2:2"),
        jpeg_bytes(scene(9, 7)),
        jpeg_bytes(scene(mode="L")),
        jpeg_bytes(scene(), **rich_metadata()),
    ],
    ids=["colour", "low quality", "odd size", "tiny", "greyscale", "metadata"],
)
def test_unmodified_file_comes_back_bit_for_bit(jpeg: bytes) -> None:
    assert JpegImage.from_bytes(jpeg).to_bytes() == jpeg


@pytest.mark.parametrize(
    "options",
    [{"progressive": True}, {"optimize": True}, {"restart_marker_blocks": 8}],
    ids=["progressive", "optimized", "restart markers"],
)
def test_other_encodings_keep_every_coefficient_and_the_metadata(
    options: dict[str, Any],
) -> None:
    jpeg = jpeg_bytes(scene(), **options, **rich_metadata())

    rewritten = JpegImage.from_bytes(jpeg).to_bytes()

    assert_same_coefficients(JpegImage.from_bytes(jpeg), JpegImage.from_bytes(rewritten))
    assert np.array_equal(pixels_of(jpeg), pixels_of(rewritten))
    with Image.open(io.BytesIO(rewritten)) as image:
        assert image.getexif()[0x0112] == 6
        assert image.info["icc_profile"] == b"profile" * 50
        assert image.info["comment"] == b"hello"
        assert image.info["dpi"] == (300, 300)


def test_any_number_of_metadata_segments_is_kept() -> None:
    # jpeglib itself writes past the end of an array when there are more than 50.
    jpeg = with_segments(jpeg_bytes(scene()), [(0xFE, b"comment %d" % i) for i in range(200)])

    assert JpegImage.from_bytes(jpeg).to_bytes() == jpeg


def test_extra_pictures_after_the_first_are_dropped_with_their_index() -> None:
    # Phones append depth maps and HDR data, and point to them with an "MPF" segment.
    jpeg = jpeg_bytes(scene())
    phone_photo = with_segments(jpeg, [(0xE2, b"MPF\0index")]) + jpeg

    assert JpegImage.from_bytes(phone_photo).to_bytes() == jpeg


def test_changed_coefficients_are_saved() -> None:
    image = JpegImage.from_bytes(jpeg_bytes(scene()))
    image.components[0][3, 4, 1, 2] = 17
    image.components[2][1, 2, 0, 3] = -9

    saved = JpegImage.from_bytes(image.to_bytes())

    assert_same_coefficients(saved, image)
    assert saved.components[0][3, 4, 1, 2] == 17


def test_size_and_luma_steps_describe_the_picture() -> None:
    jpeg = jpeg_bytes(scene(333, 217), quality=50)

    image = JpegImage.from_bytes(jpeg)

    assert (image.width, image.height) == (333, 217)
    assert image.luma_steps[0].tolist() == [16, 11, 10, 16, 24, 40, 51, 61]
    assert image.luma_steps[:, 0].tolist() == [16, 12, 14, 14, 18, 24, 49, 72]


@pytest.mark.parametrize("shared_table", [False, True])
def test_refining_a_step_does_not_change_the_picture(shared_table: bool) -> None:
    tables = [[24] * 64] if shared_table else [[24] * 64, [30] * 64]
    jpeg = jpeg_bytes(scene(), quality=50, qtables=tables, subsampling="4:4:4")
    image = JpegImage.from_bytes(jpeg)

    image.refine_luma_step(1, 2, largest=5)

    refined = JpegImage.from_bytes(image.to_bytes())
    assert refined.luma_steps[1, 2] == 4  # The largest divisor of 24 that is at most 5.
    assert refined.luma_steps[2, 1] == 24
    assert np.array_equal(pixels_of(jpeg), pixels_of(image.to_bytes()))


def test_refining_a_prime_step_goes_down_to_one() -> None:
    image = JpegImage.from_bytes(jpeg_bytes(scene(), quality=50, qtables=[[13] * 64]))

    image.refine_luma_step(1, 2, largest=5)

    assert image.luma_steps[1, 2] == 1


def test_large_step_tables_are_kept() -> None:
    # Steps above 255 need a different table layout in the file.
    wide = bytes([0x10]) + struct.pack(">64H", *range(300, 364))
    jpeg = with_segments(
        jpeg_bytes(scene(mode="L")).replace(b"\xff\xdb", b"\xff\xfe"), [(0xDB, wide)]
    )
    jpeg = FRAME.sub(lambda found: b"\xff\xc1" + found[0][2:], jpeg, count=1)

    image = JpegImage.from_bytes(jpeg)

    assert image.luma_steps[0, :3].tolist() == [300, 301, 305]
    assert np.array_equal(JpegImage.from_bytes(image.to_bytes()).luma_steps, image.luma_steps)


GOOD = jpeg_bytes(scene(64, 48))


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"", "not a JPEG"),
        (noise_png(), "not a JPEG"),
        (GOOD[:2], "damaged"),
        (GOOD[:100], "damaged"),
        (GOOD[: len(GOOD) // 2], "damaged"),
        (with_frame(GOOD, 1, struct.pack(">H", 0)), "damaged"),
        (with_frame(GOOD, 1, struct.pack(">HH", 8_000, 8_000)), "pixels"),
        (with_frame(GOOD, 1, struct.pack(">HH", 65_500, 65_500)), "pixels"),
        (with_frame(GOOD, 0, b"\x0c"), "Only 8-bit"),
        (jpeg_bytes(scene(64, 48, "CMYK")), "Only 8-bit"),
        (FRAME.sub(lambda found: b"\xff\xc9" + found[0][2:], GOOD), "not supported"),
        (with_segments(GOOD, [(0xC0, struct.pack(">BHHB", 8, 48, 64, 3))]), "damaged"),
        (with_segments(GOOD, [(0xC0, b"\x08")]), "damaged"),
        (with_segments(GOOD, [(0xDB, bytes(65))], before=b"\xff\xda"), "damaged"),
        (GOOD[:2] + b"\xff\xfe\x00\x01" + GOOD[2:], "damaged"),
    ],
    ids=[
        "empty",
        "png",
        "start only",
        "cut in header",
        "cut in pixels",
        "zero height",
        "64MP",
        "4290MP",
        "12-bit",
        "cmyk",
        "arithmetic coding",
        "two frames",
        "short frame",
        "zero steps",
        "impossible length",
    ],
)
def test_unusable_file_is_refused(data: bytes, reason: str) -> None:
    with pytest.raises(CarrierError, match=reason):
        JpegImage.from_bytes(data)


def test_impossible_coefficients_are_refused_before_saving_can_fail() -> None:
    image = JpegImage.from_bytes(jpeg_bytes(scene(64, 48), optimize=True))
    image.components[0][0, 0, 0, 1] = 1023
    JpegImage.from_bytes(image.to_bytes())
    # The first entry of the first AC Huffman table now stands for a larger value than allowed.
    jpeg = image.to_bytes()
    table = jpeg.index(b"\xff\xc4\x00\xb5\x10") + 5 + 16

    with pytest.raises(CarrierError, match="damaged"):
        JpegImage.from_bytes(jpeg[:table] + b"\x0f" + jpeg[table + 1 :])


def test_file_with_endless_scans_is_refused() -> None:
    # Each scan costs a few bytes but makes the decoder visit the whole picture again.
    jpeg = jpeg_bytes(scene(64, 48), progressive=True)
    last_scan = jpeg[jpeg.rindex(b"\xff\xda") : -2]

    with pytest.raises(CarrierError, match="damaged"):
        JpegImage.from_bytes(jpeg[:-2] + last_scan * 1000 + jpeg[-2:])


def test_no_copy_of_the_picture_stays_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    JpegImage.from_bytes(GOOD).to_bytes()
    with pytest.raises(CarrierError):
        JpegImage.from_bytes(GOOD[: len(GOOD) // 2])

    assert list(tmp_path.iterdir()) == []


@settings(max_examples=300, deadline=None)
@given(
    progressive=st.booleans(),
    edits=st.lists(
        st.tuples(st.floats(0, 1), st.integers(0, 6), st.binary(max_size=6)), min_size=1, max_size=4
    ),
)
def test_corrupted_file_never_crashes(
    progressive: bool, edits: list[tuple[float, int, bytes]]
) -> None:
    data = jpeg_bytes(scene(40, 24), progressive=progressive)
    for where, removed, added in edits:
        start = int(where * len(data))
        data = data[:start] + added + data[start + removed :]

    try:
        JpegImage.from_bytes(data).to_bytes()
    except CarrierError:
        return


@pytest.mark.parametrize(
    ("offset", "value"),
    [
        (14, b"\x4a"),  # The last component asks for quantization table 74. There are only four.
        (8, b"\x04"),
        (7, b"\x00"),  # The first component has no samples at all.
        (7, b"\x51"),  # Five samples in a row are more than the format allows.
        (10, b"\x15"),
        (9, b"\x01"),  # Two components with the same number.
        (-1, b"\x14"),  # The header claims to be longer than its three components.
    ],
)
def test_impossible_frame_headers_are_refused(offset: int, value: bytes) -> None:
    """The C library has to be protected from them, so they are refused before it sees them."""
    jpeg = jpeg_bytes(scene(40, 24))
    check_jpeg(jpeg)

    with pytest.raises(CarrierError):
        check_jpeg(with_frame(jpeg, offset, value))


def test_a_missing_quantization_table_is_refused() -> None:
    jpeg = jpeg_bytes(scene(40, 24))

    with pytest.raises(CarrierError):
        JpegImage.from_bytes(with_frame(jpeg, 11, b"\x03"))  # Allowed, but there is no table 3.
