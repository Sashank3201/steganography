"""A real browser that visits the finished system.

These tests need everything to be running, so they are skipped unless PAGE says where the page is:

    docker compose up -d --wait
    PAGE=http://localhost:8000 uv run pytest tests/browser

They use the Chrome of this computer, or the program that BROWSER names. With ENGINE=firefox or
ENGINE=webkit (Safari), they use the ones that "playwright install" has downloaded.
"""

import os
from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, StorageState, sync_playwright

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
def guest(browser: Browser) -> StorageState:
    """Share one guest account, because the server limits how many one address may create."""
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
def page(browser: Browser, guest: StorageState, problems: list[str]) -> Iterator[Page]:
    """Open the page, and make sure that it neither causes complaints nor talks to others."""
    context = browser.new_context(base_url=PAGE, storage_state=guest)
    page = context.new_page()

    def check(address: str) -> None:
        if not address.startswith((PAGE, "blob:", "data:")):
            problems.append(f"The page contacted {address}")

    page.on("request", lambda request: check(request.url))
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on(
        "console",
        lambda message: problems.append(message.text) if message.type == "error" else None,
    )
    page.goto("/")
    yield page
    context.close()
    assert problems == []
