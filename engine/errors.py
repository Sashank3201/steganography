"""Errors the engine raises. Every message is safe to show to a user."""


class StegError(Exception):
    """Base class for every expected engine failure."""


class CarrierError(StegError):
    """The file is not an image this engine can use."""


class CapacityError(StegError):
    """The message does not fit in the image."""


class UnmarkableError(StegError):
    """The image cannot carry a mark that would survive a leak."""


class WeakPasswordError(StegError):
    """The password is too short to protect a message."""


class NoMessageError(StegError):
    """Nothing was found. A wrong password looks exactly the same as a clean image."""


class UnsupportedVersionError(StegError):
    """The message was written in a payload format this engine does not know."""


class DamagedMessageError(StegError):
    """A message is there, but it was altered after it was embedded."""
