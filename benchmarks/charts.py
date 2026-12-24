"""Draw the charts for the README from the measured results."""

from pathlib import Path
from typing import Any

import matplotlib as mpl

mpl.use("svg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

from benchmarks.attacks import crop, one_after_the_other, recompress, resize
from benchmarks.common import as_jpeg
from benchmarks.pages import page
from engine.watermark.marks import Original
from tests.jpegs import pixels_of

INK, QUIET_INK, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"

# A method has the same colour in every chart. The set was checked for colour-blind readers.
COLOURS = {
    "PNG": "#257de0",
    "JPEG, plain": "#f47230",
    "JPEG, secret": "#00b894",
    "JPEG, robust": "#6a4ce2",
}

STYLE: Any = {
    "font.family": "sans-serif",
    "font.sans-serif": ["Inter", "Helvetica Neue", "Arial", "Liberation Sans", "DejaVu Sans"],
    "font.size": 11,
    "text.color": INK,
    "axes.edgecolor": AXIS,
    "axes.labelcolor": QUIET_INK,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.spines.left": False,
    "axes.grid": True,
    "axes.axisbelow": True,
    "grid.color": GRID,
    "grid.linewidth": 0.8,
    "xtick.color": AXIS,
    "xtick.labelcolor": QUIET_INK,
    "ytick.labelcolor": QUIET_INK,
    "ytick.left": False,
    "lines.linewidth": 2,
    "lines.markersize": 7,
    # The same numbers should always give the same file.
    "svg.hashsalt": "steg-platform",
}


def draw(results: dict[str, Any], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with mpl.rc_context(STYLE):
        # Pixels, so not a vector graphic. Without the metadata, the same picture is the same file.
        marks_picture().savefig(folder / "marks.png", dpi=200, metadata={"Software": None})
    charts = {
        "detection": detection_chart,
        "quality": quality_chart,
        "robustness": robustness_chart,
    }
    with mpl.rc_context(STYLE):
        for name, chart in charts.items():
            figure = chart(results)
            figure.savefig(folder / f"{name}.svg", metadata={"Date": None})
            plt.close(figure)


def marks_picture() -> Figure:
    """Show a part of a page next to its marked copy, the mark itself, and a leak."""
    original = as_jpeg(page(3), 90)
    copy = Original(original).copy(bytes(range(32)), 1)
    leak = one_after_the_other(crop(10), resize(60), recompress(50))(copy)
    left, top, width, height = 60, 50, 420, 262
    before, after = (
        pixels_of(image)[top : top + height, left : left + width] for image in (original, copy)
    )
    scale = 1 / 0.6
    small = pixels_of(leak)
    panels = {
        "The original": before,
        "A marked copy": after,
        "The mark, 16 times stronger": np.clip(128 + 16 * (after - before), 0, 255),
        "The leak: cropped, shrunk, recompressed": small[
            : round(height / scale), : round(width / scale)
        ],
    }
    figure, axes = plt.subplots(2, 2, figsize=(8.4, 5.9))
    for ax, (title, pixels) in zip(axes.flat, panels.items(), strict=True):
        ax.imshow(pixels.astype(np.uint8), interpolation="nearest", aspect="auto")
        ax.set_title(title, loc="left", fontsize=11, pad=6)
        ax.set(xticks=[], yticks=[])
        for side in ax.spines.values():
            side.set(visible=True, color=AXIS)
    figure.subplots_adjust(
        left=0.005, right=0.995, top=0.95, bottom=0.005, wspace=0.03, hspace=0.14
    )
    return figure


def detection_chart(results: dict[str, Any]) -> Figure:
    detection = results["detection"]
    width, height = detection["photo size"]
    figure, axes = _chart(
        "How long can a message get before it is noticed?",
        f"How often our best detector picks the altered photo out of a clean and an altered one\n"
        f"({detection['photos']} photos of {width}\u00d7{height} pixels, "
        "detector trained for exactly this method and message size)",
    )
    best = {
        name: [max(rates) for rates in zip(*method["auc"].values(), strict=True)]
        for name, method in detection["methods"].items()
    }
    _lines(
        axes,
        detection,
        best,
        {
            "PNG": (2048, (-10, 3), "right"),
            "JPEG, plain": (64, (-10, 3), "right"),
            "JPEG, secret": (2048, (10, -8), "left"),
        },
    )
    _reference(axes, 0.5, "coin toss")
    _mark_limit(axes, detection["methods"]["JPEG, secret"], best["JPEG, secret"])
    axes.set_ylim(0.48, 1.015)
    axes.yaxis.set_major_formatter(FuncFormatter(lambda share, _: f"{share:.0%}"))
    _size_axis(axes, detection)
    return figure


def quality_chart(results: dict[str, Any]) -> Figure:
    detection = results["detection"]
    figure, axes = _chart(
        "How much does hiding a message change the picture?",
        "Average PSNR in decibels. Higher is better, and above 40 changes are hard to see.",
    )
    psnr = {name: method["psnr"] for name, method in detection["methods"].items()}
    starts = {
        name: (method["sizes"][0], (0, 10), "left") for name, method in detection["methods"].items()
    }
    _lines(axes, detection, psnr, starts)
    _reference(axes, 40, "changes are hard to see above this")
    axes.yaxis.set_major_formatter(FuncFormatter(lambda decibels, _: f"{decibels:.0f} dB"))
    _size_axis(axes, detection)
    return figure


def robustness_chart(results: dict[str, Any]) -> Figure:
    robustness = results["robustness"]
    qualities, recovered, wrong = [], [], []
    for name, attack in robustness["attacks"].items():
        if name.startswith("JPEG quality "):
            qualities.append(int(name.split()[-1]))
            recovered.append(attack["robust"])
            wrong.append(attack["wrong bits"])
    figure, axes = _chart(
        "Error correction hides the damage until there is too much of it",
        f"Robust mode after saving the image again, average of {robustness['photos']} photos",
    )
    _line(axes, qualities, recovered, COLOURS["JPEG, robust"])
    _line(axes, qualities, wrong, QUIET_INK)
    axes.annotate("Messages read back", (85, 1), (0, -16), textcoords="offset points", ha="center")
    axes.annotate(
        "Bits that arrive wrong", (85, 0), (0, 12), textcoords="offset points", ha="center"
    )
    axes.set_ylim(-0.03, 1.05)
    axes.yaxis.set_major_formatter(FuncFormatter(lambda share, _: f"{share:.0%}"))
    axes.invert_xaxis()
    axes.set_xticks(qualities)
    axes.set_xlabel("JPEG quality of the second save")
    return figure


def _chart(title: str, subtitle: str) -> tuple[Figure, Axes]:
    figure, axes = plt.subplots(figsize=(8, 4.8))
    lines = subtitle.count("\n") + 1
    figure.subplots_adjust(left=0.09, right=0.97, bottom=0.13, top=0.88 - 0.047 * lines)
    figure.text(0.02, 0.945, title, fontsize=14, fontweight="semibold")
    figure.text(0.02, 0.925, subtitle, fontsize=10, color=QUIET_INK, va="top", linespacing=1.4)
    axes.grid(visible=False, axis="x")
    return figure, axes


def _line(axes: Axes, x: list[Any], y: list[Any], colour: str) -> None:
    axes.plot(x, y, "o-", color=colour, markeredgecolor="white", markeredgewidth=1.5)


def _lines(
    axes: Axes,
    detection: dict[str, Any],
    values: dict[str, list[float]],
    names: dict[str, tuple[int, tuple[int, int], str]],
) -> None:
    """Draw one line per method, and write its name next to the point for this size or above."""
    for name, heights in values.items():
        sizes = detection["methods"][name]["sizes"]
        _line(axes, sizes, heights, COLOURS[name])
        size, offset, align = names[name]
        point = next(point for point in zip(sizes, heights, strict=True) if point[0] >= size)
        axes.annotate(
            name, point, offset, textcoords="offset points", ha=align, fontweight="medium"
        )


def _mark_limit(axes: Axes, secret: dict[str, Any], heights: list[float]) -> None:
    """Show where secret mode stops accepting longer messages in a typical photo."""
    limit = secret["capacity"][1]
    height = float(np.interp(np.log2(limit), np.log2(secret["sizes"]), heights))
    axes.annotate(
        "secret mode's limit\nin a typical photo",
        (limit, height),
        (34, -14),
        textcoords="offset points",
        color=QUIET_INK,
        fontsize=10,
        va="center",
        arrowprops={"arrowstyle": "-", "color": QUIET_INK, "linewidth": 1, "shrinkB": 5},
    )


def _reference(axes: Axes, height: float, name: str) -> None:
    axes.axhline(height, color=QUIET_INK, linewidth=1.2, dashes=(6, 4), zorder=1)
    axes.annotate(
        name,
        (0, height),
        (4, 4),
        xycoords=("axes fraction", "data"),
        textcoords="offset points",
        color=QUIET_INK,
        fontsize=10,
    )


def _size_axis(axes: Axes, detection: dict[str, Any]) -> None:
    sizes = sorted({size for method in detection["methods"].values() for size in method["sizes"]})
    axes.set_xscale("log", base=2)
    axes.set_xticks(sizes)
    axes.set_xticklabels([f"{size:,}" if size < 1024 else f"{size // 1024}K" for size in sizes])
    axes.minorticks_off()
    axes.set_xlabel("Message size in bytes")
