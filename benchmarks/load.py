"""How long do people wait if fifty of them use the service at the same time?

    ATTEMPTS_PER_MINUTE=1000 docker compose up --detach --wait
    uv run --with locust==2.48.0 locust --locustfile benchmarks/load.py --headless \\
        --host http://localhost:8000 --users 50 --spawn-rate 10 --run-time 2m

Each of them uploads a photo, hides a message in it, waits until that is done and downloads the
result, over and over again. ATTEMPTS_PER_MINUTE is needed because all of them come from the same
address, and normally one address may only create ten accounts per minute.
"""

import io
import time
import uuid
from pathlib import Path
from typing import Any

from locust import HttpUser, between, events, task
from locust.env import Environment
from PIL import Image

SAMPLE = Path(__file__).parents[1] / "web" / "assets" / "sample-photo.jpg"
SIZE = (2000, 1500)  # Three megapixels, about as much as messengers send.


def photo() -> bytes:
    output = io.BytesIO()
    Image.open(SAMPLE).resize(SIZE, Image.Resampling.LANCZOS).save(output, "JPEG", quality=90)
    return output.getvalue()


PHOTO = photo()


class Person(HttpUser):
    wait_time = between(1, 5)

    def on_start(self) -> None:
        token = self.client.post("/v1/auth/guest", name="Become a guest").json()["access_token"]
        self.client.headers["Authorization"] = f"Bearer {token}"

    def post(self, path: str, name: str, **body: object) -> dict[str, Any]:
        key = {"Idempotency-Key": str(uuid.uuid4())}
        answer: dict[str, Any] = self.client.post(path, name=name, headers=key, **body).json()
        return answer

    @task
    def hide_a_message(self) -> None:
        file_id = self.post("/v1/files", "Upload the photo", files={"file": PHOTO})["id"]
        order = {"file_id": file_id, "message": "Meet me at noon. " * 20, "password": "a" * 12}
        started = time.time()
        job = self.post("/v1/stego/embed", "Start the job", json=order)
        while job["status"] in ("queued", "running"):
            time.sleep(0.5)
            job = self.client.get(f"/v1/jobs/{job['id']}", name="Ask how it is going").json()
        error = None if job["status"] == "done" else RuntimeError(job["error"])
        events.request.fire(
            request_type="JOB",
            name="Until the job is done",
            response_time=(time.time() - started) * 1000,
            response_length=0,
            exception=error,
        )
        if not error:
            result = job["result"]["file_id"]
            self.client.get(f"/v1/files/{result}/content", name="Download the result")
            for old in (file_id, result):  # Guests have little space.
                self.client.delete(f"/v1/files/{old}", name="Delete a file")


@events.quitting.add_listener
def summarize(environment: Environment, **_: object) -> None:
    """Print the table for the documentation."""
    print("\n| Request | How many | Half of them within | 95% of them within | Failed |")
    print("| --- | --- | --- | --- | --- |")
    for entry in sorted(environment.stats.entries.values(), key=lambda entry: entry.name):
        half, most = (entry.get_response_time_percentile(share) for share in (0.5, 0.95))
        failed = f"{entry.fail_ratio:.1%}"
        print(f"| {entry.name} | {entry.num_requests:,} | {half} ms | {most} ms | {failed} |")
