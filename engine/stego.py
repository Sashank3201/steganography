"""Hide encrypted messages in images and get them back. This is the engine's front door."""

import io
import os
from dataclasses import dataclass
from enum import StrEnum

from PIL import Image

from engine.carriers.base import Carrier
from engine.carriers.jpeg_dct import AdaptiveCarrier, JstegCarrier, QimCarrier
from engine.carriers.jpeg_file import START_OF_IMAGE, JpegImage
from engine.carriers.png_lsb import PNG_SIGNATURE, PngCarrier
from engine.crypto import KEY_SIZE, SALT_SIZE, SlotPicker, check_password_strength, derive_keys
from engine.ecc.coding import Coding, PlainCoding, RobustCoding, SyndromeCoding
from engine.ecc.reed_solomon import UncorrectableError
from engine.errors import (
    CapacityError,
    CarrierError,
    DamagedMessageError,
    NoMessageError,
    StegError,
)
from engine.payload import (
    DAMAGED,
    HEADER_SIZE,
    NO_MESSAGE,
    OVERHEAD,
    TAG_SIZE,
    open_header,
    seal,
    unseal,
)

# A robust message is only handed out if it was read back after saving at this JPEG quality.
PROMISED_QUALITY = 75

# The salt has to be found before any key exists, so its slots are public by design. The salt
# is random and reveals nothing; scattering it avoids a patch of noise in one corner.
_SALT_SLOTS_KEY = bytes(KEY_SIZE)


class Mode(StrEnum):
    """How to hide a message."""

    SECRET = "secret"  # noqa: S105 - the name of a mode, not a password
    """As hard to notice as possible."""

    ROBUST = "robust"
    """Survives JPEG recompression, but is easy to notice."""

    PLAIN = "plain"
    """Holds the most, but is easy to detect. Meant for comparison."""


@dataclass(frozen=True)
class _Channel:
    """One way of storing bytes in one image."""

    carrier: Carrier
    coding: Coding

    def space(self) -> int:
        """Return the longest message that fits, or a negative number if not even an empty one."""
        free = self.carrier.n_slots
        for size in (SALT_SIZE, HEADER_SIZE):
            free -= self.coding.slots_for(size, free)
        return self.coding.largest(free) - TAG_SIZE

    def capacity(self) -> int:
        """Like space(), but also respect how much the image can take before changes stand out.

        Only the sender can know this, because hiding a message changes it.
        """
        return min(self.space(), self.carrier.budget // 8 - OVERHEAD)


def capacity(image: bytes) -> dict[Mode, int]:
    """Return the longest message, in bytes, for each mode the image can be used with."""
    return {mode: max(0, channel.capacity()) for mode, channel in _channels(image).items()}


def embed(cover: bytes, message: bytes, password: str, mode: Mode = Mode.SECRET) -> bytes:
    """Hide an encrypted message in an image and return the new image, in the same format."""
    check_password_strength(password)
    channel = _channels(cover).get(mode)
    if channel is None:
        raise CarrierError(f"{mode.capitalize()} mode needs a JPEG image.")
    limit = channel.capacity()
    if limit < 0:
        raise CapacityError("This image is too small to hold any message.")
    if len(message) > limit:
        raise CapacityError(
            f"The message is {len(message)} bytes but this image holds at most {limit} bytes."
        )

    _write(channel, message, password)
    stego = channel.carrier.to_bytes()
    if mode is Mode.ROBUST and not _survives_recompression(stego, message, password):
        raise CarrierError(
            f"The message would not survive JPEG quality {PROMISED_QUALITY} in this image. "
            "Try a shorter message or a different image."
        )
    return stego


def extract(stego: bytes, password: str) -> bytes:
    """Recover the message that embed() hid in an image, whichever mode it used."""
    for channel in _channels(stego).values():
        try:
            return _read(channel, password)
        except NoMessageError:
            continue
    raise NoMessageError(NO_MESSAGE)


def carries_robust_message(jpeg: JpegImage) -> bool:
    """Tell whether an image holds a message in robust mode. Anyone can, even without the password.

    The salt is stored with error correction at public positions. In any other image, the odds
    that the error correction works out are practically zero.
    """
    channel = _Channel(QimCarrier(jpeg), RobustCoding())
    if channel.space() < 0:
        return False
    picker = SlotPicker(channel.carrier.n_slots)
    slots = picker.take(_SALT_SLOTS_KEY, channel.coding.slots_for(SALT_SIZE, picker.free))
    try:
        salt = channel.coding.decode(channel.carrier.read(slots), SALT_SIZE)
    except UncorrectableError:
        return False
    return salt != bytes(SALT_SIZE)  # Pictures of nothing read as zeros, which is a valid codeword.


def _channels(image: bytes) -> dict[Mode, _Channel]:
    if image.startswith(PNG_SIGNATURE):
        return {Mode.SECRET: _Channel(PngCarrier.from_bytes(image), PlainCoding())}
    if image.startswith(START_OF_IMAGE):
        jpeg = JpegImage.from_bytes(image)
        return {
            # Robust comes first because its error correction tells right away, without the slow
            # key derivation, that an image holds no robust message.
            Mode.ROBUST: _Channel(QimCarrier(jpeg), RobustCoding()),
            Mode.SECRET: _Channel(AdaptiveCarrier(jpeg), SyndromeCoding()),
            Mode.PLAIN: _Channel(JstegCarrier(jpeg), PlainCoding()),
        }
    raise CarrierError("This file is not a PNG or JPEG image.")


def _write(channel: _Channel, message: bytes, password: str) -> None:
    salt = os.urandom(SALT_SIZE)
    keys = derive_keys(password, salt)
    header, body = seal(message, keys.encryption, salt)

    carrier, coding = channel.carrier, channel.coding
    picker = SlotPicker(carrier.n_slots)
    for key, part in (
        (_SALT_SLOTS_KEY, salt),
        (keys.header_slots, header),
        (keys.body_slots, body),
    ):
        slots = picker.take(key, coding.slots_for(len(part), picker.free))
        carrier.write(slots, coding.encode(part, carrier.read(slots), carrier.costs(slots)))


def _read(channel: _Channel, password: str) -> bytes:
    if channel.space() < 0:
        raise NoMessageError(NO_MESSAGE)
    picker = SlotPicker(channel.carrier.n_slots)

    def read(key: bytes, size: int) -> bytes:
        slots = picker.take(key, channel.coding.slots_for(size, picker.free))
        return channel.coding.decode(channel.carrier.read(slots), size)

    try:
        salt = read(_SALT_SLOTS_KEY, SALT_SIZE)
        keys = derive_keys(password, salt)
        header = read(keys.header_slots, HEADER_SIZE)
    except UncorrectableError:
        raise NoMessageError(NO_MESSAGE) from None

    body_size = open_header(header).body_size
    if body_size > channel.coding.largest(picker.free):
        raise DamagedMessageError(DAMAGED)
    try:
        body = read(keys.body_slots, body_size)
    except UncorrectableError:
        raise DamagedMessageError(DAMAGED) from None
    return unseal(header, body, keys.encryption, salt)


def _survives_recompression(stego: bytes, message: bytes, password: str) -> bool:
    recompressed = io.BytesIO()
    with Image.open(io.BytesIO(stego)) as image:
        image.save(recompressed, "JPEG", quality=PROMISED_QUALITY)
    try:
        return extract(recompressed.getvalue(), password) == message
    except StegError:
        return False
