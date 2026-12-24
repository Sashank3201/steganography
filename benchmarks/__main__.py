"""Run all benchmarks, save the numbers, draw the charts and print the tables for the README.

Run with: uv run --group bench python -m benchmarks
Everything together takes about 15 minutes. Use --photos 50 for a quick look, which does not touch
the official results, and --charts-only to draw the saved numbers again.
"""

import argparse
import json
from pathlib import Path
from typing import Any

from benchmarks import detection, robustness
from benchmarks.charts import draw

RESULTS = Path(__file__).parent / "results.json"
CHARTS = Path(__file__).parent.parent / "docs" / "charts"
QUICK_LOOK = Path(__file__).parent / ".cache" / "quick look"


def tables(results: dict[str, Any]) -> str:
    lines = []
    for name, method in results["detection"]["methods"].items():
        detectors = list(method["auc"])
        unit = "bits per colour value" if name == "PNG" else "bits per nonzero coefficient"
        lines += [
            "",
            f"{name}: holds {method['capacity'][1]:,.0f} bytes in a typical photo "
            f"({method['capacity'][0]:,.0f} to {method['capacity'][2]:,.0f})",
            "",
            f"| Message (bytes) | {unit.capitalize()} | {' | '.join(detectors)} | PSNR | SSIM |",
            "| --- " * (len(detectors) + 4) + "|",
        ]
        for index, size in enumerate(method["sizes"]):
            rates = " | ".join(f"{method['auc'][detector][index]:.2f}" for detector in detectors)
            lines.append(
                f"| {size:,} | {method['rate'][index]:.3f} | {rates} "
                f"| {method['psnr'][index]:.1f} dB | {method['ssim'][index]:.4f} |"
            )

    lines += ["", "| Innocent photo | Found suspicious |", "| --- | --- |"]
    lines += [f"| {k} | {v:.1%} |" for k, v in results["detection"]["accused"].items()]

    survives = results["robustness"]
    lines += [
        "",
        f"Robust mode: PSNR {survives['psnr']['average']:.1f} dB on average, "
        f"{survives['psnr']['worst']:.1f} dB at worst; files grow by {survives['file growth']:.0%}",
        "",
        "| Attack | Robust mode | Robust mode, document | Secret mode | Bits that arrive wrong |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name, attack in survives["attacks"].items():
        wrong = "-" if attack["wrong bits"] is None else f"{attack['wrong bits']:.1%}"
        shares = " | ".join(f"{attack[key]:.0%}" for key in ("robust", "document", "secret"))
        lines.append(f"| {name} | {shares} | {wrong} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", type=int, help="use fewer photos for a quick look")
    parser.add_argument("--charts-only", action="store_true", help="do not measure again")
    options = parser.parse_args()
    few = options.photos
    if options.charts_only:
        results = json.loads(RESULTS.read_text())
    else:
        results = {
            "detection": detection.run(few or detection.PHOTOS),
            "robustness": robustness.run(min(few or robustness.PHOTOS, robustness.PHOTOS)),
        }
        results_file = QUICK_LOOK / "results.json" if few else RESULTS
        results_file.parent.mkdir(parents=True, exist_ok=True)
        results_file.write_text(json.dumps(results, indent=1) + "\n")
    charts = QUICK_LOOK if few else CHARTS
    draw(results, charts)
    print(tables(results))
    print(f"\nThe charts are in {charts}")


if __name__ == "__main__":
    main()
