"""Inputs that once broke something must never do so again, and every fuzz target has to work."""

from pathlib import Path

import pytest

from engine.errors import StegError
from tests.fuzz.targets import TARGETS, run, seeds


@pytest.fixture(autouse=True)
def cheap_passwords(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("engine.crypto.ARGON2_ITERATIONS", 1)
    monkeypatch.setattr("engine.crypto.ARGON2_MEMORY_KIB", 64)


REGRESSIONS = sorted((Path(__file__).parent / "fuzz" / "regressions").iterdir())


@pytest.mark.parametrize("path", REGRESSIONS, ids=lambda path: path.name)
def test_inputs_found_by_the_fuzzer_stay_harmless(path: Path) -> None:
    target = path.name.split("-")[0]

    run(target, path.read_bytes())


@pytest.mark.parametrize("name", TARGETS)
def test_fuzz_targets_accept_what_is_valid(name: str) -> None:
    """A target that refuses its own starting points would never reach the interesting code."""
    accepted = 0
    for seed in seeds(name):
        try:
            TARGETS[name](seed)
        except StegError:
            continue
        accepted += 1

    if name == "payload":
        assert accepted == 0  # Sealed with another password.
    else:
        assert accepted >= 1
