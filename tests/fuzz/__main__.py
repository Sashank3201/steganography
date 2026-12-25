"""Fuzz everything that reads data from strangers.

Every target for a minute: uv run --all-groups --extra service python -m tests.fuzz
Only one, for ten minutes: the same command with: jpeg --seconds 600

An input that breaks something is saved in tests/fuzz/.found. To fix it, copy it to
tests/fuzz/regressions first. From then on, the normal tests try it, too.
"""

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import atheris

# The fuzzer has to see which lines an input reaches, so it changes these packages while they are
# loaded. If they were loaded before, it would be blind and only try meaningless bytes.
with atheris.instrument_imports(include=["engine", "PIL"]):
    from tests.fuzz.targets import TARGETS, prepare, run, seeds

FOLDER = Path(__file__).parent
CORPUS, FOUND = FOLDER / ".corpus", FOLDER / ".found"
MEMORY_DISK = Path("/dev/shm")  # noqa: S108 - not a file, but where to keep temporary ones

ROUND = 60
"""The fuzzer starts afresh after this many seconds, and continues with what it has learned."""

# How the fuzzer ends if an input was too slow, or if the memory ran out.
TOO_SLOW, TOO_LARGE = 70, 71


def fuzz(name: str, seconds: int) -> None:
    """Fuzz one target in this process, which ends with an error as soon as something breaks."""
    prepare()
    corpus = CORPUS / name  # Inputs that reached something new.
    options = {
        "max_total_time": seconds,
        "max_len": 20_000,
        "rss_limit_mb": 2500,
        "timeout": 30,
        "artifact_prefix": f"{FOUND}/{name}-",
        "print_final_stats": 1,
    }
    arguments = [f"-{key}={value}" for key, value in options.items()]
    atheris.Setup([sys.argv[0], *arguments, str(corpus)], lambda data: run(name, data))
    atheris.Fuzz()


def fuzz_in_rounds(name: str, seconds: int) -> bool:
    """Fuzz one target in processes of its own, and tell how it went."""
    prepare()
    corpus = CORPUS / name
    corpus.mkdir(parents=True, exist_ok=True)
    FOUND.mkdir(exist_ok=True)
    for number, seed in enumerate(seeds(name)):
        (corpus / f"seed-{number}").write_bytes(seed)
    environment = dict(os.environ)
    if MEMORY_DISK.is_dir():  # Every JPEG passes through a temporary file.
        environment["TMPDIR"] = str(MEMORY_DISK)

    inputs, reached, end = 0, "0", time.monotonic() + seconds
    while (left := round(end - time.monotonic())) > 0:
        length = str(min(ROUND, left))
        command = [sys.executable, "-m", "tests.fuzz", name, "--here", "--seconds", length]
        result = subprocess.run(command, capture_output=True, env=environment, check=False)
        output = result.stderr.decode(errors="replace")
        inputs += int((re.findall(r"number_of_executed_units: *(\d+)", output) or ["0"])[-1])
        reached = (re.findall(r"cov: (\d+)", output) or [reached])[-1]
        if result.returncode != 0 and _really_breaks(name, result.returncode):
            print(f"{name:9} BROKE after {inputs:,} inputs\n{output[-3000:]}", flush=True)
            return False
    print(
        f"{name:9} held for {inputs:,} inputs that reached {reached} places in the code", flush=True
    )
    return True


def _really_breaks(name: str, code: int) -> bool:
    """Try slow and large findings again, alone in a new process.

    The fuzzer never lets go of the pictures that it has watched, so its own memory fills up sooner
    or later. That is no reason to blame the last input.
    """
    if code not in (TOO_SLOW, TOO_LARGE):
        return True
    for path in [*FOUND.glob(f"{name}-timeout-*"), *FOUND.glob(f"{name}-oom-*")]:
        alone = [sys.executable, "-m", "tests.fuzz.alone", name, str(path)]
        if subprocess.run(alone, check=False).returncode != 0:
            return True
        path.unlink()
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", choices=TARGETS, help="fuzz only this one")
    parser.add_argument("--seconds", type=int, default=ROUND, help="how long to fuzz each target")
    parser.add_argument("--here", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.here:
        fuzz(options.target, options.seconds)
        return
    names = [options.target] if options.target else list(TARGETS)
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        held = list(pool.map(lambda name: fuzz_in_rounds(name, options.seconds), names))
    sys.exit(0 if all(held) else 1)


if __name__ == "__main__":
    main()
