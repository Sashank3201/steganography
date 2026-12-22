"""Which attacks does a hidden message survive?

Run with: uv run --group bench python -m benchmarks.robustness
"""

from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import numpy as np

import engine.crypto
from benchmarks.attacks import ATTACKS, Attack
from benchmarks.pictures import COVER_QUALITY, covers
from engine.carriers.jpeg_dct import QimCarrier
from engine.carriers.jpeg_file import JpegImage
from engine.errors import StegError
from engine.stego import Mode, embed, extract
from tests.jpegs import pixels_of

PASSWORD = "benchmark password"  # noqa: S105 - protects nothing
MESSAGE = b"Meet at the usual place, 9pm"

# Every try hides the message in other places, which decides whether a borderline attack succeeds.
TRIES = 5


@dataclass
class Result:
    recovered: dict[Mode, list[int]]
    """For each attack, how many tries got the message back."""
    psnr: dict[Mode, float]
    growth: dict[Mode, float]
    wrong_bits: list[float]


def measure(cover: bytes) -> Result:
    # Deriving keys is slow on purpose, to protect passwords. It has no influence on robustness.
    engine.crypto.ARGON2_ITERATIONS, engine.crypto.ARGON2_MEMORY_KIB = 1, 64

    copies = {mode: [embed(cover, MESSAGE, PASSWORD, mode) for _ in range(TRIES)] for mode in Mode}
    return Result(
        recovered={
            mode: [sum(_recovers(attack(copy)) for copy in copies[mode]) for attack in ATTACKS]
            for mode in Mode
        },
        psnr={mode: _psnr(cover, copies[mode][0]) for mode in Mode},
        growth={mode: len(copies[mode][0]) / len(cover) - 1 for mode in Mode},
        wrong_bits=_wrong_bits(cover),
    )


def _recovers(jpeg: bytes) -> bool:
    try:
        return extract(jpeg, PASSWORD) == MESSAGE
    except StegError:
        return False


def _psnr(before: bytes, after: bytes) -> float:
    return float(10 * np.log10(255**2 / np.mean((pixels_of(before) - pixels_of(after)) ** 2)))


def _wrong_bits(cover: bytes) -> list[float]:
    """Fill every slot, to have enough bits to count, and see how many each attack flips."""
    carrier = QimCarrier(JpegImage.from_bytes(cover))
    slots = np.arange(carrier.n_slots)
    bits = np.random.default_rng(0).integers(0, 2, carrier.n_slots, dtype=np.uint8)
    carrier.write(slots, bits)
    full = carrier.to_bytes()

    def share(attack: Attack) -> float:
        attacked = QimCarrier(JpegImage.from_bytes(attack(full)))
        if attacked.n_slots != carrier.n_slots:
            return float("nan")  # The size changed, so the slots no longer line up.
        return float(np.mean((attacked.read(slots) > 0.5) != bits))

    return [share(attack) for attack in ATTACKS]


def main() -> None:
    pictures = covers()
    with ProcessPoolExecutor() as pool:
        results = dict(zip(pictures, pool.map(measure, pictures.values()), strict=True))

    print(
        f"{len(results)} pictures at JPEG quality {COVER_QUALITY}, {len(MESSAGE)}-byte message, "
        f"{TRIES} tries each\n"
    )
    print("| Attack | Secret mode | Robust mode | Bits wrong before correction |")
    print("| --- | --- | --- | --- |")
    for index, attack in enumerate(ATTACKS):
        secret, robust = (
            sum(result.recovered[mode][index] for result in results.values())
            / (TRIES * len(results))
            for mode in Mode
        )
        wrong = np.mean([result.wrong_bits[index] for result in results.values()])
        shown = "-" if np.isnan(wrong) else f"{wrong:.1%}"
        print(f"| {attack} | {secret:.0%} | {robust:.0%} | {shown} |")

    print("\nWhere robust mode fails for some pictures only:")
    for index, attack in enumerate(ATTACKS):
        rates = {name: result.recovered[Mode.ROBUST][index] for name, result in results.items()}
        weak = [f"{name} {rate}/{TRIES}" for name, rate in rates.items() if rate < TRIES]
        if weak and any(rates.values()):
            print(f"- {attack}: {', '.join(weak)}")

    print()
    for mode in Mode:
        psnr = [result.psnr[mode] for result in results.values()]
        growth = np.mean([result.growth[mode] for result in results.values()])
        print(
            f"{mode}: PSNR {min(psnr):.1f} dB at worst, {np.mean(psnr):.1f} dB on average; "
            f"files change size by {growth:+.1%} on average"
        )


if __name__ == "__main__":
    main()
