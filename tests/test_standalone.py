"""The page without a server. tests/browser visits it in a real browser."""

import io
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from standalone import build
from tests.jpegs import jpeg_bytes, landscape


@pytest.fixture(scope="module")
def program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Unpack our code as the browser does."""
    folder = tmp_path_factory.mktemp("program")
    zipfile.ZipFile(io.BytesIO(build.our_code())).extractall(folder)
    return folder


def in_the_browser(program: Path, story: str) -> str:
    """Run some lines with only our packed code and the packages that also exist in the browser."""
    begin = f"import sys; sys.path[:0] = [{str(program)!r}]\n"
    done = subprocess.run(
        [sys.executable, "-c", begin + SETUP + story],
        cwd=program,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


SETUP = """
import io, json
from pathlib import Path
from PIL import Image, ImageChops
from standalone.in_browser import run

photo = Path("photo.jpg").read_bytes()
names = ["Amit", "Maria", "../Tom"]

def as_leak(copy, quality=60, scale=0.7):
    image = Image.open(io.BytesIO(copy)).convert("RGB")
    image = image.resize((int(image.width * scale), int(image.height * scale)))
    output = io.BytesIO()
    image.save(output, "JPEG", quality=quality)
    return output.getvalue()
"""


@pytest.fixture(autouse=True)
def photo(program: Path) -> None:
    (program / "photo.jpg").write_bytes(jpeg_bytes(landscape(640, 480)))


def test_a_leak_is_traced_without_the_jpeg_library(program: Path) -> None:
    result = in_the_browser(
        program,
        """
import jpeglib
assert jpeglib.__file__.startswith(str(Path.cwd())), "This is the real library."
made = run("mark", photo, names)["result"]
leak = as_leak(made["copies"][1])
found = run("trace", made["original"], made["key"], names, leak)["result"]
nobody = run("trace", made["original"], made["key"], names, as_leak(photo))["result"]
print(json.dumps([found["best_match"]["recipient"], found["summary"], nobody["best_match"]]))
""",
    )

    assert result == '["Maria", "This was made from the copy of Maria.", null]'


def test_the_page_can_show_where_the_mark_was_found(program: Path) -> None:
    result = in_the_browser(
        program,
        """
made = run("mark", photo, names)["result"]
original, key = made["original"], made["key"]
run("warm_up", original)
assert run("copies", original, key, [2, 0])["result"] == [made["copies"][2], made["copies"][0]]
found = run("trace", original, key, names, as_leak(made["copies"][1]))["result"]
nobody = run("trace", original, key, names, as_leak(photo))["result"]
for evidence in found["evidence"], nobody["evidence"]:
    print(len(evidence), len(evidence[0]), max(map(max, evidence)) > 0.2)
""",
    )

    assert result.splitlines() == ["15 20 True", "15 20 False"]


def test_the_archive_has_a_harmless_name_for_everybody(program: Path) -> None:
    result = in_the_browser(
        program,
        """
import zipfile
made = run("mark", photo, names)["result"]
archive = zipfile.ZipFile(io.BytesIO(run("pack", names, made["copies"])["result"]))
assert archive.read(archive.namelist()[2]) == made["copies"][2]
print(archive.namelist())
""",
    )

    assert result == "['01 Amit.png', '02 Maria.png', '03 ___Tom.png']"


def test_messages_and_checks_work_with_png(program: Path) -> None:
    result = in_the_browser(
        program,
        """
password = "correct horse battery"
pictures = run("hide", photo, "Meet me at nine. ✓", password)["result"]
hidden = pictures["after"]
before, after = (Image.open(io.BytesIO(pictures[name])) for name in ("before", "after"))
assert (before.format, before.size) == (after.format, after.size) == ("PNG", (640, 480))
assert max(high for _, high in ImageChops.difference(before, after).getextrema()) == 1
print(run("read", hidden, password)["result"].encode())
print(run("read", hidden, "something else")["problem"])
print(0 <= run("check", hidden)["result"]["suspicion"] <= 1)
""",
    )

    message, problem, checked = result.splitlines()
    assert message == str("Meet me at nine. ✓".encode())
    assert "password is wrong" in problem
    assert checked == "True"


def test_what_does_not_work_is_explained(program: Path) -> None:
    result = in_the_browser(
        program,
        """
huge = io.BytesIO()
Image.new("RGB", (4001, 4001)).save(huge, "PNG")
print(run("read", photo, "correct horse battery")["problem"])
print(run("check", photo)["problem"])
print(run("check", huge.getvalue())["problem"])
print(run("mark", b"This is not a picture.", names)["problem"])
print(run("mark", photo[:-2000], names)["problem"])
print(run("mark", photo, [f"Person {number}" for number in range(21)])["problem"])
print(run("mark", photo, [])["problem"])
print(run("mark", photo, ["Tom", "Amit", "Tom"])["problem"])
print(run("hide", photo, "Hello", "short")["problem"])
""",
    )

    read, check, huge, text, damaged, many, nobody, twice, password = result.splitlines()
    assert "needs a PNG file" in read
    assert "needs a PNG file" in check
    assert "16 megapixels" in huge
    assert "JPEG" in text
    assert "damaged" in damaged
    assert "1 to 20 people" in many
    assert "1 to 20 people" in nobody
    assert "same name" in twice
    assert "12" in password


def test_large_pictures_are_made_smaller(program: Path) -> None:
    """Phones take pictures that would need too much time and memory in a browser."""
    result = in_the_browser(
        program,
        """
sizes = {}
for kind, size in ("JPEG", (3200, 2000)), ("PNG", (3200, 2000)), ("WEBP", (2000, 3200)):
    large = io.BytesIO()
    Image.open(io.BytesIO(photo)).resize(size).save(large, kind)
    made = run("mark", large.getvalue(), names)["result"]
    print(Image.open(io.BytesIO(made["copies"][0])).size)
    leak = as_leak(made["copies"][1], scale=0.5)
    found = run("trace", made["original"], made["key"], names, leak)["result"]
    assert found["best_match"]["recipient"] == "Maria"
""",
    )

    assert result.splitlines() == ["(2529, 1581)", "(2529, 1581)", "(1581, 2529)"]


def test_a_leak_may_be_larger_than_the_copy(program: Path) -> None:
    result = in_the_browser(
        program,
        """
made = run("mark", photo, names)["result"]
leak = as_leak(made["copies"][2], quality=85, scale=7)
assert Image.open(io.BytesIO(leak)).width == 4480
print(run("trace", made["original"], made["key"], names, leak)["result"]["summary"])
""",
    )

    assert result == "This was made from the copy of ../Tom."


def test_too_little_memory_is_explained(program: Path) -> None:
    result = in_the_browser(
        program,
        """
import cv2
from standalone import in_browser

def full(*_):
    raise MemoryError

def full_in_opencv(*_):
    raise cv2.error("OpenCV(4.11.0): Insufficient memory")

for error in full, full_in_opencv:
    in_browser.describe = error
    print(run("check", photo)["problem"])
""",
    )

    assert result.splitlines() == ["Your browser does not have enough memory for this picture."] * 2


def test_a_changed_download_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(build, "CACHE", tmp_path / "cache")
    (tmp_path / "package").write_bytes(b"Not what we expect")

    with pytest.raises(SystemExit, match="not the file that we know"):
        build.download((tmp_path / "package").as_uri(), "0" * 64)

    assert not (tmp_path / "cache").exists()


def test_the_same_code_is_always_packed_in_the_same_way() -> None:
    assert build.our_code() == build.our_code()


def test_pictures_from_phones_stay_upright(program: Path) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Taken with the phone turned by 90 degrees.
    with Image.open(program / "photo.jpg") as image:
        image.save(program / "turned.jpg", exif=exif)
        image.resize((3200, 2400)).save(program / "large.jpg", exif=exif)

    result = in_the_browser(
        program,
        """
for name in "turned.jpg", "large.jpg":
    made = run("mark", Path(name).read_bytes(), names)["result"]
    print(Image.open(io.BytesIO(made["copies"][0])).size)
""",
    )

    assert result.splitlines() == ["(480, 640)", "(1732, 2309)"]
