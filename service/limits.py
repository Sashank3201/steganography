"""Slow down whoever asks too often."""

import math
import time

from redis import Redis

from service.errors import ServiceError


def check_rate(redis: Redis, name: str, who: str, limit: int, seconds: int) -> None:
    """Count one more request and raise ServiceError if there were too many lately.

    Counting per minute alone would allow twice the limit around the turn of a minute. So the
    previous minute counts too, in proportion to how much of it lies within the last 60 seconds.
    """
    now = time.time()
    window, elapsed = int(now // seconds), now % seconds / seconds
    current, previous = (f"rate:{name}:{who}:{number}" for number in (window, window - 1))
    with redis.pipeline() as pipeline:
        pipeline.incr(current)
        pipeline.expire(current, 2 * seconds)
        pipeline.get(previous)
        count, _, before = pipeline.execute()
    if count + int(before or 0) * (1 - elapsed) > limit:
        redis.decr(current)  # Refused requests do not count, or impatient clients never get in.
        wait = math.ceil(seconds * (1 - elapsed))
        raise ServiceError(
            429,
            "too_many_requests",
            f"Too many requests. Try again in {_in_words(wait)}.",
            headers={"Retry-After": str(wait)},
        )


def _in_words(seconds: int) -> str:
    """Nobody wants to wait for 61,234 seconds."""
    for unit, length in (("hours", 3600), ("minutes", 60)):
        if seconds >= 2 * length:
            return f"{math.ceil(seconds / length)} {unit}"
    return f"{seconds} seconds"
