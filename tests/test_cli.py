import re
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from cli.main import app
from engine.stego import Mode, capacity
from tests.images import noise_png
from tests.jpegs import jpeg_bytes, recompress, scene

PASSWORD = "correct horse battery"


@pytest.fixture
def cover(tmp_path: Path) -> Path:
    path = tmp_path / "cover.png"
    path.write_bytes(noise_png())
    return path


@pytest.fixture
def stego(tmp_path: Path) -> Path:
    return tmp_path / "stego.png"


def run(
    *args: str | Path, password: str | None = PASSWORD, stdin: str | bytes | None = None
) -> Result:
    return CliRunner().invoke(
        app, [str(arg) for arg in args], input=stdin, env={"STEG_PASSWORD": password}
    )


def without_colour(text: str) -> str:
    """Typer colours its usage errors on some systems, including GitHub Actions."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_embed_then_extract_prints_the_message(cover: Path, stego: Path) -> None:
    embedded = run("embed", cover, stego, "--message", "meet at 9 \N{EM DASH} caf\u00e9")
    extracted = run("extract", stego)

    assert embedded.exit_code == 0, embedded.output
    assert extracted.exit_code == 0, extracted.output
    assert extracted.stdout_bytes.decode() == "meet at 9 \N{EM DASH} caf\u00e9"


def test_files_round_trip_byte_for_byte(cover: Path, stego: Path, tmp_path: Path) -> None:
    secret, recovered = tmp_path / "secret.bin", tmp_path / "recovered.bin"
    secret.write_bytes(bytes(range(256)))

    run("embed", cover, stego, "--message-file", secret)
    run("extract", stego, "--output", recovered)

    assert recovered.read_bytes() == bytes(range(256))


def test_message_can_be_piped_in(cover: Path, stego: Path) -> None:
    run("embed", cover, stego, "--message-file", "-", stdin=b"from a pipe\n")

    assert run("extract", stego).stdout_bytes == b"from a pipe\n"


def test_password_is_prompted_for_twice_and_never_shown(cover: Path, stego: Path) -> None:
    embedded = run(
        "embed", cover, stego, "-m", "hi", password=None, stdin=f"{PASSWORD}\n{PASSWORD}\n"
    )
    extracted = run("extract", stego, password=None, stdin=f"{PASSWORD}\n")

    assert embedded.exit_code == 0, embedded.output
    assert extracted.stdout.endswith("hi")
    assert PASSWORD not in embedded.output + extracted.output


def test_wrong_password_fails_cleanly(cover: Path, stego: Path) -> None:
    run("embed", cover, stego, "-m", "hi")

    result = run("extract", stego, password="incorrect horse battery")

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error: No hidden message found.")


def test_message_that_does_not_fit_leaves_no_file_behind(cover: Path, stego: Path) -> None:
    result = run("embed", cover, stego, "-m", "x" * 10_000)

    assert result.exit_code == 1
    assert "holds at most" in result.stderr
    assert not stego.exists()


def test_robust_message_survives_a_recompressed_jpeg(tmp_path: Path) -> None:
    cover, stego = tmp_path / "cover.jpg", tmp_path / "stego.jpg"
    cover.write_bytes(jpeg_bytes(scene()))

    embedded = run("embed", cover, stego, "-m", "still here", "--mode", "robust")
    stego.write_bytes(recompress(stego.read_bytes(), 75))

    assert embedded.exit_code == 0, embedded.output
    assert run("extract", stego).stdout == "still here"


def test_capacity_lists_every_mode_the_image_can_use(cover: Path, tmp_path: Path) -> None:
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(jpeg_bytes(scene()))
    png_size, jpeg_sizes = capacity(cover.read_bytes()), capacity(photo.read_bytes())

    assert run("capacity", cover).stdout == f"secret: {png_size[Mode.SECRET]} bytes\n"
    assert run("capacity", photo).stdout == (
        f"secret: {jpeg_sizes[Mode.SECRET]} bytes\n"
        f"robust: {jpeg_sizes[Mode.ROBUST]} bytes\n"
        f"plain: {jpeg_sizes[Mode.PLAIN]} bytes\n"
    )


@pytest.mark.parametrize("options", [[], ["-m", "a", "-f", "-"]])
def test_embed_needs_exactly_one_message(cover: Path, stego: Path, options: list[str]) -> None:
    result = run("embed", cover, stego, *options)

    assert result.exit_code == 2
    assert "Give either --message or --message-file." in without_colour(result.stderr)


@pytest.mark.parametrize("command", ["embed", "extract"])
def test_existing_files_are_only_replaced_with_force(
    cover: Path, stego: Path, tmp_path: Path, command: str
) -> None:
    run("embed", cover, stego, "-m", "hi")
    target = tmp_path / "precious.txt"
    target.write_text("precious")
    args: list[str | Path] = (
        ["embed", cover, target, "-m", "hi"]
        if command == "embed"
        else ["extract", stego, "-o", target]
    )

    refused = run(*args)

    assert refused.exit_code == 1
    assert "--force" in refused.stderr
    assert target.read_text() == "precious"
    assert run(*args, "--force").exit_code == 0
    assert target.read_bytes() != b"precious"


def test_unwritable_output_fails_cleanly(cover: Path, tmp_path: Path) -> None:
    result = run("embed", cover, tmp_path / "missing" / "out.png", "-m", "hi")

    assert result.exit_code == 1
    assert result.stderr.startswith("Error: ")
