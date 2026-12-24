import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image

from engine.carriers.jpeg_dct import JstegCarrier
from engine.carriers.jpeg_file import JpegImage
from engine.detect.features import filter_features, histogram_features
from engine.errors import CarrierError
from tests.jpegs import jpeg_bytes, scene

both = pytest.mark.parametrize("features", [histogram_features, filter_features])


def opened(picture: Image.Image, quality: int = 90) -> JpegImage:
    return JpegImage.from_bytes(jpeg_bytes(picture, quality))


def filled_with_jsteg(image: JpegImage) -> JpegImage:
    carrier = JstegCarrier(image)
    bits = np.random.default_rng(0).integers(0, 2, carrier.n_slots, dtype=np.uint8)
    carrier.write(np.arange(carrier.n_slots), bits)
    return JpegImage.from_bytes(carrier.to_bytes())


@both
@pytest.mark.parametrize("quality", [30, 75, 100])
def test_features_have_the_same_length_for_every_image(features: object, quality: int) -> None:
    assert callable(features)
    small, large = features(opened(scene(64, 48, "L"), quality)), features(opened(scene(), quality))

    assert small.shape == large.shape
    assert np.isfinite(small).all()
    assert np.isfinite(large).all()


@both
def test_flat_image_gives_finite_features(features: object) -> None:
    assert callable(features)
    assert np.isfinite(features(opened(Image.new("RGB", (64, 64), "white")))).all()


@both
@pytest.mark.parametrize("size", [(8, 8), (16, 16), (200, 16), (16, 200)])
def test_tiny_images_are_refused(features: object, size: tuple[int, int]) -> None:
    assert callable(features)
    with pytest.raises(CarrierError, match="too small"):
        features(opened(scene(*size)))


def test_jsteg_shows_as_an_imbalance_between_opposite_values() -> None:
    # JSteg turns some -1 into -2 but never touches 1, so 1 becomes more frequent than -1.
    clean = opened(scene(640, 480))
    imbalance_of_one = 218  # The first feature after the 218 comparisons with the shifted copy.

    before = histogram_features(clean)[imbalance_of_one]
    after = histogram_features(filled_with_jsteg(clean))[imbalance_of_one]

    assert abs(before) < 0.002
    assert after > 0.01


def test_histogram_features_barely_react_to_moving_the_picture() -> None:
    picture = scene(640, 480)

    here = histogram_features(opened(picture.crop((0, 0, 560, 400))))
    there = histogram_features(opened(picture.crop((8, 8, 568, 408))))

    assert np.abs(here - there).max() < 0.05


def test_filter_features_match_the_slow_definition() -> None:
    image = opened(scene(48, 40, "L"), quality=75)

    assert np.allclose(filter_features(image), slow_filter_features(image), atol=1e-6)


def slow_filter_features(image: JpegImage) -> NDArray[np.float64]:
    """Slide each 8x8 wave over every pixel, and count the results by position in the block."""
    x, waves = np.arange(8), []
    for frequency in range(8):
        wave = np.cos((2 * x + 1) * frequency * np.pi / 16) / 2
        waves.append(wave / np.sqrt(2) if frequency == 0 else wave)
    values = image.components[0] * image.luma_steps
    rows, columns = values.shape[:2]
    pixels = np.zeros((rows * 8, columns * 8))
    for row, column, u, v in np.ndindex(rows, columns, 8, 8):
        block = values[row, column, u, v] * np.outer(waves[u], waves[v])
        pixels[row * 8 : row * 8 + 8, column * 8 : column * 8 + 8] += block

    unit = image.luma_steps.mean() / 7.2
    features = []
    for u, v in [(row, column) for column in range(1, 8) for row in range(8 - column, 8)]:
        counts = np.zeros((25, 5))
        for y, x0 in np.ndindex((rows - 1) * 8, (columns - 1) * 8):
            window = pixels[y : y + 8, x0 : x0 + 8]
            level = min(4, round(abs((window * np.outer(waves[u], waves[v])).sum()) / unit))
            # Positions the same distance from the block's edges are counted together.
            counts[min(y % 8, 8 - y % 8) * 5 + min(x0 % 8, 8 - x0 % 8), level] += 1
        features.append(counts[:, :4] / counts.sum(axis=1, keepdims=True))
    return np.concatenate(features).reshape(-1)
