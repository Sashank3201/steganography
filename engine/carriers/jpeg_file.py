"""Read and write a JPEG's quantized DCT coefficients without ever recompressing it.

jpeglib does the entropy coding, but it was made for research, not for hostile files: it corrupts
memory when a file has more than 50 metadata segments, and it believes whatever size the header
claims. So this module takes the file apart itself, hands over only the parts that hold the
picture, and puts the metadata back afterwards.
"""

import re
import struct
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Self

import jpeglib
import numpy as np
from numpy.typing import NDArray

from engine.carriers.base import check_size
from engine.errors import CarrierError

START_OF_IMAGE = b"\xff\xd8"
MAX_COEFFICIENT = 1023  # The most that fits the standard 8-bit Huffman tables.

_END_OF_IMAGE = b"\xff\xd9"
_START_OF_SCAN = 0xDA
_QUANTIZATION_TABLES = 0xDB
_FRAMES = (0xC0, 0xC1, 0xC2)  # Baseline, extended and progressive, all Huffman-coded.
_OTHER_TABLES = (0xC4, 0xDD)  # Huffman tables and the restart interval.
_METADATA = (*range(0xE0, 0xF0), 0xFE)

# Inside compressed pixels, FF 00 stands for a plain FF byte, and FF D0 to FF D7 are resync points.
_NEXT_MARKER = re.compile(rb"\xff+([^\x00\xd0-\xd7\xff])")

# Files list the 64 steps diagonally, from low to high frequencies.
_ZIGZAG = sorted(range(64), key=lambda i: (i // 8 + i % 8, i if (i // 8 + i % 8) % 2 else -i))

# Real progressive files have about 10 scans. Each one makes the decoder visit the whole picture,
# so a small file with thousands of them could keep it busy for hours.
_MAX_SCANS = 100

_DAMAGED = "This JPEG is damaged and cannot be read."

# The newest bundled version of the libjpeg variant that browsers use and fuzz.
jpeglib.version.set("turbo210")


class JpegImage:
    """A JPEG's coefficients, free to be changed, together with everything needed to save it."""

    def __init__(self, decoded: Any, metadata: list[bytes]) -> None:
        self._decoded = decoded
        self._metadata = metadata
        self.width: int = decoded.width
        self.height: int = decoded.height
        self.components: list[NDArray[np.int16]] = [
            component for component in (decoded.Y, decoded.Cb, decoded.Cr) if component is not None
        ]
        """One array per colour component, luma first: block row, block column, then 8x8."""
        self._table_numbers = [int(number) for number in decoded.quant_tbl_no]
        self._tables = {
            number: decoded.qt[number].astype(np.int64)
            for number in sorted(set(self._table_numbers))
        }

    @classmethod
    def from_bytes(cls, data: bytes) -> Self:
        """Decode a JPEG from an untrusted source, or raise CarrierError."""
        if not data.startswith(START_OF_IMAGE):
            raise CarrierError("This file is not a JPEG image.")
        metadata, picture = _take_apart(data)
        plain = _put_together(segment for _, segment in picture)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "image.jpg")
            path.write_bytes(plain)
            try:
                decoded = jpeglib.read_dct(str(path))
                decoded.load()
            except OSError as error:
                raise CarrierError(_DAMAGED) from error
        image = cls(decoded, metadata)
        image._check_values()
        return image

    def to_bytes(self) -> bytes:
        """Encode the coefficients as they are. Nothing is recompressed, so nothing is lost."""
        # Given a table, jpeglib also renumbers the colour components, which would mark the file
        # as its work. Given a plain number, it copies both from the original.
        self._decoded.qt = 0
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "image.jpg")
            self._decoded.write_dct(str(path))
            _, picture = _take_apart(path.read_bytes())
        tables = (_table_segment(number, table) for number, table in self._tables.items())
        others = (segment for kind, segment in picture if kind != _QUANTIZATION_TABLES)
        return _put_together([*self._metadata, *tables, *others])

    @property
    def luma_steps(self) -> NDArray[np.int64]:
        """The quantization steps of the luma component, as an 8x8 array."""
        steps: NDArray[np.int64] = self._tables[self._table_numbers[0]]
        return steps

    def refine_luma_step(self, row: int, column: int, largest: float) -> None:
        """Split one luma step into finer ones, leaving the picture exactly as it is.

        A coefficient of 3 with a step of 12 means the same as a 12 with a step of 3, but the
        second form can also express the values in between.
        """
        step = int(self.luma_steps[row, column])
        finer = max(d for d in range(1, step + 1) if step % d == 0 and (d <= largest or d == 1))
        self.luma_steps[row, column] = finer
        for component, number in zip(self.components, self._table_numbers, strict=True):
            if number == self._table_numbers[0]:  # Some files use one table for every component.
                values = component[:, :, row, column].astype(np.int64) * (step // finer)
                component[:, :, row, column] = np.clip(values, -MAX_COEFFICIENT, MAX_COEFFICIENT)

    def _check_values(self) -> None:
        """Refuse values no real picture has. Saving them would fail halfway, and jpeglib would
        then leave a copy of the picture on disk.
        """
        for component in self.components:
            lowest = np.full(64, -MAX_COEFFICIENT)
            lowest[0] = -1024  # Only the average brightness of a black block goes this low.
            blocks = component.reshape(-1, 64)
            if blocks.max() > MAX_COEFFICIENT or (blocks.min(axis=0) < lowest).any():
                raise CarrierError(_DAMAGED)
        if any((table == 0).any() for table in self._tables.values()):
            raise CarrierError(_DAMAGED)


def check_jpeg(data: bytes) -> None:
    """Refuse files that are damaged, unusual or too large, without decoding the picture."""
    _take_apart(data)


def _segments(data: bytes) -> Iterator[tuple[int, bytes]]:
    """Yield every segment of a JPEG up to the end of the first picture."""
    position = len(START_OF_IMAGE)
    while marker := _NEXT_MARKER.search(data, position):
        kind = marker[1][0]
        if kind == _END_OF_IMAGE[1]:
            return
        start = marker.end() - 2
        size = int.from_bytes(data[start + 2 : start + 4])
        end = start + 2 + size
        if size < 2 or end > len(data):
            raise CarrierError(_DAMAGED)
        if kind == _START_OF_SCAN:  # The compressed pixels follow, up to the next marker.
            following = _NEXT_MARKER.search(data, end)
            end = following.start() if following else len(data)
        yield kind, data[start:end]
        position = end
    raise CarrierError(_DAMAGED)  # The end is missing, so part of the picture is too.


def _take_apart(data: bytes) -> tuple[list[bytes], list[tuple[int, bytes]]]:
    """Split a JPEG into metadata and picture segments, refusing anything unusual."""
    metadata, picture = [], []
    frames = scans = 0
    for kind, segment in _segments(data):
        if kind in _METADATA:
            # "MPF" lists further pictures stored after this one, which are not kept.
            if segment[4:8] != b"MPF\0":
                metadata.append(segment)
            continue
        if kind in _FRAMES:
            _check_frame(segment)
            frames += 1
        elif kind == _START_OF_SCAN:
            scans += 1
        elif kind not in (_QUANTIZATION_TABLES, *_OTHER_TABLES):
            raise CarrierError("This kind of JPEG is not supported.")
        picture.append((kind, segment))
    if frames != 1 or not 1 <= scans <= _MAX_SCANS:
        raise CarrierError(_DAMAGED)
    return metadata, picture


def _put_together(segments: Iterator[bytes] | list[bytes]) -> bytes:
    return b"".join([START_OF_IMAGE, *segments, _END_OF_IMAGE])


def _check_frame(segment: bytes) -> None:
    try:
        precision, height, width, components = struct.unpack_from(">BHHB", segment, 4)
    except struct.error:
        raise CarrierError(_DAMAGED) from None
    if precision != 8 or components not in (1, 3):
        raise CarrierError("Only 8-bit greyscale and colour JPEGs are supported, not CMYK.")
    # Three bytes for each component: its number, how finely it is sampled, and its steps.
    numbers, samplings, tables = (segment[start::3] for start in (10, 11, 12))
    if (
        width == 0
        or height == 0
        or len(segment) != 10 + 3 * components
        or len(set(numbers)) != components
        or not all(1 <= size <= 4 for sampling in samplings for size in divmod(sampling, 16))
        or max(tables) > 3
    ):
        raise CarrierError(_DAMAGED)
    check_size(width, height)


def _table_segment(number: int, table: NDArray[np.int64]) -> bytes:
    steps = table.reshape(-1)[_ZIGZAG]
    wide = steps.max() > 255
    body = bytes([wide << 4 | number]) + steps.astype(">u2" if wide else "u1").tobytes()
    return struct.pack(">BBH", 0xFF, _QUANTIZATION_TABLES, len(body) + 2) + body
