"""Failures that the user should hear about."""

from collections.abc import Mapping

from engine.errors import (
    CapacityError,
    CarrierError,
    DamagedMessageError,
    NoMessageError,
    StegError,
    UnmarkableError,
    UnsupportedVersionError,
    WeakPasswordError,
)

_ENGINE_CODES: Mapping[type[StegError], str] = {
    CapacityError: "message_too_long",
    CarrierError: "unsuitable_image",
    DamagedMessageError: "damaged_message",
    NoMessageError: "no_message",
    UnmarkableError: "unmarkable_image",
    UnsupportedVersionError: "unsupported_version",
    WeakPasswordError: "weak_password",
}


class ServiceError(Exception):
    """An expected failure. The message is safe to show to the user."""

    def __init__(
        self, status: int, code: str, message: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def from_engine(error: StegError) -> ServiceError:
    """Turn an engine error, whose messages are always safe, into one with a stable code."""
    return ServiceError(422, _ENGINE_CODES[type(error)], str(error))


def not_found(what: str) -> ServiceError:
    """Say the same whether something never existed or belongs to somebody else."""
    return ServiceError(404, "not_found", f"There is no {what} with this ID.")
