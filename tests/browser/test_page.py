import base64
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image
from playwright.sync_api import Browser, Page, expect

from tests.browser.conftest import PAGE
from tests.jpegs import jpeg_bytes, landscape

SLOW = 60_000
"""Milliseconds that something may take on a slow computer."""


@pytest.fixture
def picture(tmp_path: Path) -> Path:
    path = tmp_path / "plan.jpg"
    path.write_bytes(jpeg_bytes(landscape(640, 480)))
    return path


def hand_out(page: Page) -> None:
    page.get_by_role("button", name="Hand out five copies").click()
    expect(page.get_by_role("heading", name="You are the leaker")).to_be_visible(timeout=SLOW)


def verdict(page: Page) -> str:
    page.get_by_role("button", name="Find the leaker").click()
    return answer(page)


def answer(page: Page) -> str:
    expect(page.locator("#verdict")).to_be_visible(timeout=SLOW)
    return page.locator("#verdict").text_content() or ""


def glow(page: Page, left: float, top: float, width: float, height: float) -> float:
    """Return how much of an area is lit up in the picture that shows the evidence."""
    lit = """(canvas, [left, top, width, height]) => {
        const [w, h] = [canvas.width, canvas.height];
        const area = [left * w, top * h, width * w, height * h];
        const { data } = canvas.getContext("2d").getImageData(...area);
        let lit = 0;
        for (let i = 0; i < data.length; i += 4) lit += data[i] > 120 && data[i + 1] > 110;
        return 4 * lit / data.length;
    }"""
    share: float = page.locator("#night").evaluate(lit, [left, top, width, height])
    return share


def test_a_stranger_can_trace_a_leak_without_signing_up(browser: Browser) -> None:
    context = browser.new_context(base_url=PAGE)
    page = context.new_page()
    page.goto("/")

    hand_out(page)

    text = verdict(page)
    assert "It was the copy of Maria, board" in text
    assert "That is what you picked" in text
    assert "one in a trillion" in text
    context.close()


def test_a_stranger_gets_strict_rules_for_the_browser(browser: Browser) -> None:
    """They only count if the web server sends them, and every web server has its own settings."""
    context = browser.new_context(base_url=PAGE)
    headers = context.request.get("/").headers
    context.close()

    rules = headers["content-security-policy"]
    assert "default-src 'none'" in rules
    assert "connect-src 'self'" in rules
    assert "'unsafe-" not in rules
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"


def test_a_stranger_loads_the_program_only_once(browser: Browser, has_server: bool) -> None:
    if has_server:
        pytest.skip("With a server, there is no program to load.")
    context = browser.new_context(base_url=PAGE)
    folder = re.search(r'FOLDER = "(.+?)"', context.request.get("/worker.js").text())
    assert folder
    response = context.request.head(f"/{folder[1]}/engine.zip")
    context.close()

    assert response.ok
    assert "immutable" in response.headers["cache-control"]


def black_out(page: Page) -> None:
    """Drag over a part of the page: 30% of the width and 20% of the height."""
    expect(page.locator("#sheet")).to_have_attribute("aria-busy", "false")
    page.evaluate("scrollTo(0, 0)")
    area = page.locator("#picture").bounding_box()
    assert area
    page.mouse.move(area["x"] + 0.2 * area["width"], area["y"] + 0.2 * area["height"])
    page.mouse.down()
    page.mouse.move(area["x"] + 0.5 * area["width"], area["y"] + 0.4 * area["height"], steps=3)
    page.mouse.up()


def brightness_in_the_box(page: Page) -> int:
    brightest: int = page.evaluate("""() => {
        const canvas = document.querySelector("#picture");
        const [x, y] = [0.35 * canvas.width, 0.3 * canvas.height];
        return Math.max(...canvas.getContext("2d").getImageData(x, y, 1, 1).data.slice(0, 3));
    }""")
    return brightest


def wait_until(page: Page, condition: Callable[[], bool]) -> None:
    """Playwright has something like this, but the strict rules of the page do not allow it."""
    for _ in range(SLOW // 100):
        if condition():
            return
        page.wait_for_timeout(100)
    pytest.fail("This never happened.")


def test_a_damaged_copy_is_still_recognised(page: Page) -> None:
    hand_out(page)
    page.get_by_label("Maria, board").uncheck()
    page.get_by_label("Kofi, auditor").check()
    page.get_by_label("Cut off the edges").fill("25")
    page.get_by_label("Shrink it to").fill("60")
    page.get_by_label("JPEG quality").fill("40")
    page.get_by_label("Turn it").fill("-3")
    page.get_by_label("Black and white").check()
    black_out(page)
    wait_until(page, lambda: brightness_in_the_box(page) < 20)

    assert "It was the copy of Kofi, auditor" in verdict(page)


def test_the_evidence_glows_where_the_mark_was_found(page: Page) -> None:
    hand_out(page)
    page.get_by_role("button", name="Start over").click()
    black_out(page)
    wait_until(page, lambda: brightness_in_the_box(page) < 20)

    verdict(page)

    assert glow(page, 0.27, 0.26, 0.16, 0.08) < 0.02
    assert glow(page, 0.55, 0.42, 0.3, 0.14) > 0.3


def test_damage_can_be_undone(page: Page) -> None:
    hand_out(page)
    before = brightness_in_the_box(page)
    undo = page.get_by_role("button", name="Undo the last box")
    expect(undo).to_be_hidden()

    black_out(page)
    wait_until(page, lambda: brightness_in_the_box(page) < 20)
    undo.click()

    wait_until(page, lambda: brightness_in_the_box(page) == before)
    expect(undo).to_be_hidden()


@pytest.mark.parametrize("way", ["Chat app", "Scanner", "Wreck it"])
def test_the_usual_ways_of_leaking_do_not_help(page: Page, way: str) -> None:
    hand_out(page)
    page.get_by_role("button", name=way).click()

    assert "It was the copy of Maria, board" in verdict(page)


def test_a_real_screenshot_can_be_pasted(page: Page, problems: list[str]) -> None:
    """The visitor takes it with any program they like, and presses Ctrl+V."""
    hand_out(page)
    page.get_by_label("Maria, board").uncheck()
    page.get_by_label("Tom, law firm").check()
    page.get_by_role("button", name="Start over").click()
    expect(page.locator("#facts")).to_contain_text("1302 pixels")
    screenshot = base64.b64encode(page.screenshot()).decode()

    paste = """picture => {
        const bytes = Uint8Array.from(atob(picture), (character) => character.charCodeAt(0));
        const clipboardData = new DataTransfer();
        clipboardData.items.add(new File([bytes], "image.png", { type: "image/png" }));
        const event = new Event("paste", { bubbles: true });
        document.dispatchEvent(Object.assign(event, { clipboardData }));
    }"""
    page.evaluate(paste, screenshot)

    text = answer(page)
    assert "It was the copy of Tom, law firm" in text
    assert "nothing but the picture that you brought" in text
    # In the engine of Safari, Playwright adds a style of its own to take a screenshot, and the
    # rules of the page forbid that.
    problems[:] = [problem for problem in problems if "apply a stylesheet" not in problem]


def test_everybody_who_blended_their_copies_is_named(page: Page) -> None:
    hand_out(page)
    page.get_by_label("Ines, press office").check()

    verdict(page)

    text = page.locator("#verdict h1").text_content() or ""
    names = re.search(r"It was blended from the copies of (.*) and (.*)", text)
    assert names
    assert set(names.groups()) == {"Maria, board", "Ines, press office"}


def test_nobody_is_named_if_too_little_is_left(page: Page) -> None:
    hand_out(page)
    page.get_by_label("Shrink it to").fill("15")
    page.get_by_label("JPEG quality").fill("5")

    assert "No reliable match" in verdict(page)

    page.get_by_role("button", name="Damage it more").click()
    page.get_by_label("Shrink it to").fill("90")
    page.get_by_label("JPEG quality").fill("80")
    assert "It was the copy of Maria, board" in verdict(page)


def test_the_mark_can_be_made_visible(page: Page) -> None:
    hand_out(page)

    page.get_by_role("button", name="Show the mark").click()

    expect(page.locator("#facts")).to_contain_text("The real mark on this copy.")
    assert glow(page, 0.1, 0.1, 0.8, 0.4) > 0.3
    # Tracing still sends the page, not the picture of the mark.
    assert "It was the copy of Maria, board" in verdict(page)


def test_a_picture_of_ones_own(page: Page, picture: Path, tmp_path: Path) -> None:
    nasty = "<img src=x onerror=alert(1)>"
    page.get_by_label("The picture, JPEG or PNG").first.set_input_files(picture)
    page.get_by_label("Who gets a copy?").fill(f"Amit\n\n{nasty}\n")
    page.get_by_role("button", name="Make the copies").click()
    with page.expect_download(timeout=SLOW) as download:
        page.get_by_role("button", name=nasty).click(timeout=SLOW)
    copy = tmp_path / "copy.jpg"
    download.value.save_as(copy)
    with page.expect_download() as download:
        page.get_by_role("button", name="Download all of them").click()
    assert download.value.suggested_filename == "copies.zip"

    page.reload()  # The page remembers whose copies it can compare with.
    page.get_by_label("The picture you found").set_input_files(copy)
    page.get_by_role("button", name="Find out whose copy it was").click()

    expect(page.locator("#find h3").last).to_have_text(f"It was the copy of {nasty}", timeout=SLOW)


def test_the_evidence_for_a_picture_of_ones_own(page: Page, picture: Path) -> None:
    page.get_by_label("The picture, JPEG or PNG").first.set_input_files(picture)
    page.get_by_label("Who gets a copy?").fill("Amit\nMaria")
    page.get_by_role("button", name="Make the copies").click()
    with page.expect_download(timeout=SLOW) as download:
        page.get_by_role("button", name="Maria").click(timeout=SLOW)

    page.get_by_label("The picture you found").set_input_files(download.value.path())
    page.get_by_role("button", name="Find out whose copy it was").click()

    expect(page.get_by_text("Where the mark was found")).to_be_visible(timeout=SLOW)
    expect(page.locator("#find figure canvas")).to_be_visible()


def test_hiding_and_reading_a_message(page: Page) -> None:
    message = "Meet me at the lighthouse.\n<b>Bring the plans.</b>"
    page.get_by_role("link", name="Hide a message").click()
    page.get_by_label("Your message").fill(message)
    page.get_by_label("A password with at least 12 characters").fill("correct horse battery")
    page.get_by_role("button", name="Hide it").click()
    changed = page.get_by_text(re.compile(r"It changed [\d,]+ of 921,600 pixels"))
    expect(changed).to_be_visible(timeout=SLOW)
    expect(page.locator("#hide figure canvas").first).to_be_visible()
    page.get_by_role("button", name="Try to read it").click()

    page.get_by_label("The password").fill("incorrect horse")
    page.get_by_role("button", name="Read it").click()
    answer = page.locator("#read .answer")
    expect(answer).to_contain_text("The password is wrong, or", timeout=SLOW)

    page.get_by_label("The password").fill("correct horse battery")
    page.get_by_role("button", name="Read it").click()
    expect(answer).to_have_text(message, timeout=SLOW)


def test_checking_a_picture(page: Page, picture: Path, has_server: bool) -> None:
    if not has_server:  # It can only check PNG files.
        photo = Image.open(picture)
        picture = picture.with_suffix(".png")
        photo.save(picture)
    page.get_by_role("link", name="Check a picture").click()
    page.locator("#suspect").set_input_files(picture)
    page.get_by_role("button", name="Look for traces").click()

    answer = page.locator("#check .answer")
    expect(answer).to_contain_text("of clean photos look less suspicious", timeout=SLOW)


@pytest.mark.parametrize(
    ("sample", "expected"),
    [("an innocent one", "Nothing unusual."), ("one with a secret", "Something may be hidden")],
)
def test_the_samples_show_the_difference(page: Page, sample: str, expected: str) -> None:
    page.goto("/#check")
    page.get_by_role("button", name=sample).click()

    expect(page.locator("#check .answer")).to_contain_text(expected, timeout=SLOW)


def test_files_that_are_no_pictures_get_a_clear_answer(
    page: Page, problems: list[str], tmp_path: Path
) -> None:
    text = tmp_path / "text.jpg"
    text.write_text("This is not a picture.")
    page.goto("/#check")
    page.locator("#suspect").set_input_files(text)
    page.get_by_role("button", name="Look for traces").click()

    expect(page.locator("#check .answer")).to_contain_text("JPEG", timeout=SLOW)
    problems.clear()  # Some browsers note that a request was refused.


@pytest.mark.usefixtures("server")
def test_the_page_works_after_the_account_is_gone(page: Page, problems: list[str]) -> None:
    page.evaluate("localStorage.setItem('token', 'expired')")
    page.reload()

    hand_out(page)

    assert page.evaluate("localStorage.getItem('token')") != "expired"
    problems.clear()


@pytest.mark.parametrize("view", ["trace", "hide", "read", "check"])
def test_nothing_sticks_out_on_a_phone(page: Page, view: str) -> None:
    page.set_viewport_size({"width": 360, "height": 740})
    page.goto(f"/#{view}")

    assert page.evaluate("document.documentElement.scrollWidth") == 360


def test_the_demo_fits_on_a_phone(page: Page) -> None:
    page.set_viewport_size({"width": 360, "height": 740})
    width = "document.documentElement.scrollWidth"
    hand_out(page)
    assert page.evaluate(width) == 360

    verdict(page)
    assert page.evaluate(width) == 360


def test_a_stranger_can_switch_off_the_internet(browser: Browser, has_server: bool) -> None:
    """If it works while the internet is switched off, nothing can be sent anywhere."""
    if has_server or browser.browser_type.name != "chromium":
        pytest.skip("Only for the version without a server. Here, only Chrome can be switched off.")
    context = browser.new_context(base_url=PAGE)
    page = context.new_page()
    page.goto("/")
    expect(page.locator("#handing")).to_contain_text("works without internet", timeout=SLOW)

    context.set_offline(True)
    page.reload()
    hand_out(page)

    assert "It was the copy of Maria, board" in verdict(page)
    context.close()


def test_smuggled_scripts_do_not_run(page: Page, problems: list[str]) -> None:
    smuggle = """() => {
        const script = document.createElement("script");
        script.textContent = "window.smuggled = true";
        document.body.append(script);
        return "smuggled" in window;
    }"""
    assert not page.evaluate(smuggle)

    page.wait_for_function("true")  # Complaints arrive a moment later.
    problems.clear()


@pytest.mark.usefixtures("server")
def test_the_documentation_of_the_api(page: Page) -> None:
    page.get_by_role("link", name="API documentation").click()

    expect(page.locator(".opblock-summary-path").first).to_be_visible()
    assert page.locator(".opblock").count() > 20


@pytest.mark.usefixtures("server")
@pytest.mark.parametrize("path", ["/metrics", "/v1/../metrics", "/healthz/../metrics", "/.env"])
def test_what_is_internal_stays_inside(page: Page, path: str) -> None:
    answer = page.request.get(PAGE + path)

    assert answer.status == 404
