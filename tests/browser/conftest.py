"""A real browser that visits the finished page.

These tests need a page to visit, so they are skipped unless PAGE says where it is. Either the
complete system:

    docker compose up -d --wait
    PAGE=http://localhost:8000 uv run pytest tests/browser

Or the version without a server, which does everything in the browser:

    python3 standalone/build.py --serve
    PAGE=http://localhost:9000 uv run pytest tests/browser

They use the Chrome of this computer, or the program that BROWSER names. With ENGINE=firefox or
ENGINE=webkit (Safari), they use the ones that "playwright install" has downloaded.
"""

import os
from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, Request, StorageState, sync_playwright

PAGE = os.environ.get("PAGE", "").rstrip("/")


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    if not PAGE:
        pytest.skip("There is no page to visit. See tests/browser/conftest.py.")
    engine, program = os.environ.get("ENGINE", "chromium"), os.environ.get("BROWSER")
    with sync_playwright() as playwright:
        browser = getattr(playwright, engine).launch(
            executable_path=program,
            channel=None if program or engine != "chromium" else "chrome",
        )
        yield browser
        browser.close()


@pytest.fixture(scope="session")
def has_server(browser: Browser) -> bool:
    """Tell the two versions of the page apart."""
    context = browser.new_context()
    text = context.request.get(PAGE).text()
    context.close()
    return 'data-runs="server"' in text


@pytest.fixture
def server(has_server: bool) -> None:
    if not has_server:
        pytest.skip("This version of the page has no server.")


@pytest.fixture(scope="session")
def guest(browser: Browser, has_server: bool) -> StorageState:
    """Share one guest account, because the server limits how many one address may create."""
    if not has_server:
        return {"cookies": [], "origins": []}
    context = browser.new_context()
    token = context.request.post(f"{PAGE}/v1/auth/guest").json()["access_token"]
    context.close()
    return {
        "cookies": [],
        "origins": [{"origin": PAGE, "localStorage": [{"name": "token", "value": token}]}],
    }


@pytest.fixture
def problems() -> list[str]:
    """What the browser complained about. Tests that expect a complaint take it out."""
    return []


@pytest.fixture
def page(
    browser: Browser, guest: StorageState, has_server: bool, problems: list[str]
) -> Iterator[Page]:
    """Open the page, and make sure that it neither causes complaints nor talks to others."""
    # Movements and keeping everything for later only cost time here. The tests of what a stranger
    # sees and of the page without internet have them.
    context = browser.new_context(
        base_url=PAGE, storage_state=guest, reduced_motion="reduce", service_workers="block"
    )
    page = context.new_page()

    def check(request: Request) -> None:
        if not request.url.startswith((PAGE, "blob:", "data:")):
            problems.append(f"The page contacted {request.url}")
        if not has_server and request.method != "GET":
            problems.append(f"The page sent something to {request.url}")

    page.on("request", check)
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on(
        "console",
        lambda message: problems.append(message.text) if message.type == "error" else None,
    )
    page.goto("/")
    yield page
    context.close()
    assert problems == []
