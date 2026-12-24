# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx2", "pillow"]
# ///
"""Leak a confidential picture and find out who did it, using nothing but the API.

Start the service first (docker compose up), then run: uv run examples/trace_a_leak.py
Or try it with a photo of your own: uv run examples/trace_a_leak.py photo.jpg
"""

import argparse
import io
import random
import secrets
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx2
from PIL import Image, ImageDraw, ImageFont

RECIPIENTS = ["Finance team, Amit", "Law firm", "Board, Maria", "Auditors", "Press office"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("picture", type=Path, nargs="?", help="a JPEG or PNG image")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="where the service runs")
    options = parser.parse_args()
    picture = options.picture.read_bytes() if options.picture else confidential_page()

    with httpx2.Client(base_url=options.url, timeout=60) as api:
        log_in(api)
        campaign = create_campaign(api, picture)
        copies = download_copies(api, campaign["id"])
        print(f"Downloaded {len(copies)} copies that look exactly the same.")

        leaker = random.choice(RECIPIENTS)  # noqa: S311 - only decides who plays the bad guy
        leak = crop_and_recompress(copies[RECIPIENTS.index(leaker)])
        print(f"Secretly, {leaker!r} crops their copy, compresses it hard and leaks it ...")

        result = trace(api, campaign["id"], leak)
        print(f"\n  {result['summary']}")
        print(f"  Risk of blaming somebody by accident: {result['false_match_probability']}\n")
        api.delete(f"/v1/campaigns/{campaign['id']}").raise_for_status()

    match = result["best_match"]
    if match is None or match["recipient"] != leaker or result["other_matches"]:
        sys.exit("That is wrong!")
    print("That is right.")


def log_in(api: httpx2.Client) -> None:
    """Create a new account and use it from now on."""
    account = {"email": f"demo-{secrets.token_hex(8)}@example.com", "password": secrets.token_hex()}
    api.post("/v1/auth/register", json=account).raise_for_status()
    token = api.post("/v1/auth/login", json=account).raise_for_status().json()["access_token"]
    api.headers["Authorization"] = f"Bearer {token}"


def create_campaign(api: httpx2.Client, picture: bytes) -> dict[str, Any]:
    uploaded = api.post("/v1/files", files={"file": picture}).raise_for_status().json()
    body = {"name": "Q3 report", "file_id": uploaded["id"], "recipients": RECIPIENTS}
    campaign: dict[str, Any] = api.post("/v1/campaigns", json=body).raise_for_status().json()
    wait_for(api, campaign["job_id"])
    return campaign


def download_copies(api: httpx2.Client, campaign_id: str) -> list[bytes]:
    archive = api.get(f"/v1/campaigns/{campaign_id}/copies").raise_for_status().content
    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        return [opened.read(name) for name in sorted(opened.namelist())]


def crop_and_recompress(copy: bytes) -> bytes:
    """Cut off a part of every side and save the rest at a low quality."""
    with Image.open(io.BytesIO(copy)) as picture:
        x, y = picture.width // 8, picture.height // 10
        cropped = picture.convert("RGB").crop((x, y, picture.width - x // 2, picture.height - y))
    buffer = io.BytesIO()
    cropped.save(buffer, "JPEG", quality=60)
    return buffer.getvalue()


def trace(api: httpx2.Client, campaign_id: str, leak: bytes) -> dict[str, Any]:
    response = api.post(f"/v1/campaigns/{campaign_id}/trace", files={"file": leak})
    return wait_for(api, response.raise_for_status().json()["id"])


def wait_for(api: httpx2.Client, job_id: str) -> dict[str, Any]:
    """Ask for a job until it is done, and return its result."""
    while True:
        job = api.get(f"/v1/jobs/{job_id}").raise_for_status().json()
        if job["status"] == "done":
            result: dict[str, Any] = job["result"]
            return result
        if job["status"] == "failed":
            sys.exit(f"The job failed: {job['error']['message']}")
        time.sleep(0.5)


def confidential_page() -> bytes:
    """Draw a page that somebody might not want to see in the news."""
    page = Image.new("RGB", (900, 1100), "white")
    draw = ImageDraw.Draw(page)
    numbers = random.Random(0)  # noqa: S311 - only fills the page
    draw.text((70, 60), "Q3 report, confidential", fill="black", font=ImageFont.load_default(40))
    text = ImageFont.load_default(20)
    for row in range(26):
        region = f"Region {row + 1:02}: revenue {numbers.randint(100, 999)} million, "
        change = f"{numbers.uniform(-9, 9):+.1f}% against last year, {numbers.randint(5, 99)} deals"
        draw.text((70, 150 + row * 32), region + change, fill=(20, 20, 20), font=text)
    buffer = io.BytesIO()
    page.save(buffer, "PNG")
    return buffer.getvalue()


if __name__ == "__main__":
    main()
