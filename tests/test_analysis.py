import numpy as np
import pytest
from PIL import Image

from engine.carriers.jpeg_file import JpegImage
from engine.detect.analysis import MEAN_STEPS, Report, analyze, load_detectors, pixel_scores
from engine.detect.models import CleanScores
from engine.errors import CarrierError
from engine.stego import Mode, capacity, carries_robust_message, embed
from tests.images import noise_png, png_bytes
from tests.jpegs import document, jpeg_bytes, recompress, scene

PASSWORD = "correct horse battery"


def full(cover: bytes, mode: Mode = Mode.SECRET, share: float = 1) -> bytes:
    """Hide a message that uses this share of the image's capacity."""
    return embed(cover, b"x" * int(capacity(cover)[mode] * share), PASSWORD, mode)


def suspicion_of(report: Report, check: str) -> float | None:
    return next(c.suspicion for c in report.checks if c.name == check)


def test_png_with_hidden_data_is_suspicious() -> None:
    cover = png_bytes(scene(640, 480))

    clean, altered = analyze(cover), analyze(full(cover, share=0.3))

    assert clean.suspicion < 0.95 < 0.99 < altered.suspicion
    assert [check.name for check in altered.checks] == [
        "Weighted stego analysis",
        "RS analysis",
        "Chi-square test",
    ]
    assert altered.checks[0].finding.startswith("About 3")  # 30 percent, give or take a few.


def test_chi_square_notices_an_image_that_is_completely_full() -> None:
    cover = png_bytes(scene(640, 480))

    assert suspicion_of(analyze(cover), "Chi-square test") == 0
    assert (suspicion_of(analyze(full(cover)), "Chi-square test") or 0) > 0.99


@pytest.mark.parametrize(("chance", "score"), [(1e-200, 0), (1e-5, 0), (0.002, 0.002), (0.7, 0.7)])
def test_chi_square_ignores_differences_between_impossible_and_impossible(
    chance: float, score: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One in a hundred thousand is a clear no. That most photos have even less makes it no yes.
    monkeypatch.setattr("engine.detect.analysis.chance_of_even_pairs", lambda _: chance)

    assert pixel_scores(np.asarray(scene(64, 64)))["chi-square"] == score


def test_png_without_smooth_areas_gets_an_honest_answer() -> None:
    report = analyze(png_bytes(document()))

    assert suspicion_of(report, "Weighted stego analysis") is None
    assert "Cannot tell" in report.checks[0].finding


@pytest.mark.parametrize("quality", [60, 75, 85, 90, 95, 98])
def test_plain_jpeg_message_is_suspicious(quality: int) -> None:
    cover = jpeg_bytes(scene(640, 480), quality)

    report = analyze(full(cover, Mode.PLAIN))

    assert report.suspicion > 0.99
    # The even noise of the synthetic picture is unusual in itself, but its values are not.
    assert (suspicion_of(analyze(cover), "Value histogram") or 0) < 0.95
    assert (suspicion_of(report, "Value histogram") or 0) > 0.99


@pytest.mark.parametrize("quality", [None, 85, 60])
def test_robust_message_is_recognised_with_certainty(quality: int | None) -> None:
    image = full(jpeg_bytes(scene()), Mode.ROBUST, share=0.1)
    if quality:
        image = recompress(image, quality)

    report = analyze(image)

    assert report.suspicion == 1
    assert suspicion_of(report, "Robust mode") == 1


@pytest.mark.parametrize(
    "picture",
    [
        Image.new("RGB", (320, 280), "white"),
        Image.new("RGB", (320, 280), "black"),
        Image.new("L", (320, 280), 90),
        document(),
        scene(),
        scene(40, 40),
    ],
    ids=["white", "black", "grey", "document", "photo", "small"],
)
def test_clean_image_holds_no_robust_message(picture: Image.Image) -> None:
    # An empty picture reads as nothing but zeros, which is a valid codeword.
    assert not carries_robust_message(JpegImage.from_bytes(jpeg_bytes(picture)))


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"hello", "not a PNG or JPEG"),
        (noise_png()[:200], "damaged"),
        (jpeg_bytes(scene(8, 8)), "too small"),
    ],
    ids=["text", "damaged", "tiny"],
)
def test_unusable_file_is_refused(data: bytes, reason: str) -> None:
    with pytest.raises(CarrierError, match=reason):
        analyze(data)


def test_tiny_png_can_be_analyzed() -> None:
    assert 0 <= analyze(noise_png(2, 2)).suspicion < 1


def test_shipped_detectors_are_complete() -> None:
    arrays = load_detectors()
    names = ["png/weighted", "png/rs", "png/chi-square", "png/overall"]
    names += [f"jpeg/{q}/{kind}" for q in MEAN_STEPS for kind in ("histogram", "filter", "overall")]

    for name in names:
        kind = f"{name}/clean" if name.startswith("jpeg") and "overall" not in name else name
        scores = CleanScores.load(arrays, kind).scores
        assert len(scores) >= 500
        assert (np.diff(scores) >= 0).all()
