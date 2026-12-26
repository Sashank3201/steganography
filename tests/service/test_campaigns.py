import io
import zipfile
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import pytest
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import event, select, update

from service import files
from service.backend import Backend
from service.db.models import Campaign, File, Job, JobType, Recipient
from service.errors import ServiceError
from service.worker.campaigns import mark_copies
from service.worker.run import run
from tests.images import png_bytes
from tests.jpegs import jpeg_bytes, landscape, pixels_of
from tests.service.conftest import error_of, finished, upload
from tests.service.test_accounts import everything_in

PICTURE = jpeg_bytes(landscape(400, 300))
RECIPIENTS = ["Finance team, Amit", "Law firm", "../../etc/passwd", "Größe & Söhne 財務"]


def create(client: TestClient, image: bytes = PICTURE, **options: Any) -> dict[str, Any]:
    body = {"name": "Q3 report", "file_id": upload(client, image), "recipients": RECIPIENTS}
    response = client.post("/v1/campaigns", json=body | options)
    assert response.status_code == 202, response.text
    campaign: dict[str, Any] = response.json()
    return campaign


def copies_of(client: TestClient, campaign: dict[str, Any]) -> list[bytes]:
    response = client.get(f"/v1/campaigns/{campaign['id']}/copies")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        return [archive.read(name) for name in archive.namelist()]


def trace(client: TestClient, campaign: dict[str, Any], leak: bytes) -> dict[str, Any]:
    response = client.post(f"/v1/campaigns/{campaign['id']}/trace", files={"file": leak})
    job = finished(client, response)
    assert job["status"] == "done", job
    result: dict[str, Any] = job["result"]
    return result


def cropped_and_recompressed(image: bytes) -> bytes:
    with Image.open(io.BytesIO(image)) as picture:
        return jpeg_bytes(picture.crop((30, 20, 360, 280)), 70)


def test_a_leak_is_traced_to_the_right_recipient(alice: TestClient) -> None:
    campaign = create(alice)
    copies = copies_of(alice, campaign)

    for label, copy in zip(RECIPIENTS, copies, strict=True):
        result = trace(alice, campaign, cropped_and_recompressed(copy))

        assert result["best_match"]["recipient"] == label
        assert result["best_match"]["score"] > 0.4
        assert result["other_matches"] == []
        assert result["runner_up_score"] < 0.2
        assert {entry["recipient"] for entry in result["scores"]} == set(RECIPIENTS)
        assert result["scores"][0] == {"recipient": label, "score": result["best_match"]["score"]}
        assert 0 < result["false_match_probability"] <= 1e-6
        assert result["visible"] == pytest.approx(0.7, abs=0.1)
        assert max(map(max, result["evidence"])) > 0.3
        assert result["summary"] == f"This was made from the copy of {label}."


def test_a_campaign_describes_itself(alice: TestClient) -> None:
    created = create(alice)
    assert created["status"] == "preparing"
    job = alice.get(f"/v1/jobs/{created['job_id']}").json()
    assert (job["status"], job["result"]) == ("done", {"copies": 4})

    campaign = alice.get(f"/v1/campaigns/{created['id']}").json()
    assert campaign["status"] == "ready"
    assert [recipient["label"] for recipient in campaign["recipients"]] == RECIPIENTS
    single = alice.get(f"/v1/files/{campaign['recipients'][1]['marked_file_id']}/content")
    assert single.content == copies_of(alice, campaign)[1]

    summary = {key: campaign[key] for key in ("id", "name", "status", "created_at")}
    assert alice.get("/v1/campaigns").json() == {"items": [summary], "next_cursor": None}


def test_large_campaigns_need_no_more_queries_than_small_ones(
    alice: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("service.queue.send", lambda *_: None)
    queries: list[str] = []

    @event.listens_for(backend.engine, "before_cursor_execute")
    def count(_: object, __: object, statement: str, *___: object) -> None:
        queries.append(statement)

    needed = []
    for size in (1, 40):
        campaign = create(alice, recipients=[f"Person {number}" for number in range(size)])
        with backend.sessions.begin() as session:
            owner_id = session.query(Campaign).one().owner_id
            people = session.scalars(select(Recipient)).all()
        copies = [files.add(backend, owner_id, PICTURE, timedelta(days=1)) for _ in people]
        with backend.sessions.begin() as session:
            for person, copy in zip(people, copies, strict=True):
                session.get_one(Recipient, person.id).marked_file_id = copy.id
            session.execute(update(Campaign).values(status="ready"))
        for method, path in (("GET", ""), ("GET", "/copies"), ("DELETE", "")):
            queries.clear()
            alice.request(method, f"/v1/campaigns/{campaign['id']}{path}")
            needed.append((method, path, len(queries)))
    event.remove(backend.engine, "before_cursor_execute", count)

    assert needed[:2] == needed[3:5]  # Deleting takes one more query for each file.


def test_copies_differ_but_look_the_same(alice: TestClient) -> None:
    copies = copies_of(alice, create(alice))

    assert len(set(copies)) == 4
    for copy in copies:
        assert np.abs(pixels_of(copy) - pixels_of(PICTURE)).mean() < 1.5


def test_the_zip_contains_only_harmless_names(alice: TestClient) -> None:
    response = alice.get(f"/v1/campaigns/{create(alice)['id']}/copies")

    assert response.headers["Content-Type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "001 Finance team, Amit.jpg",
            "002 Law firm.jpg",
            "003 _.._etc_passwd.jpg",
            "004 Größe _ Söhne 財務.jpg",
        ]


def test_png_originals_give_png_copies(alice: TestClient) -> None:
    campaign = create(alice, png_bytes(landscape(200, 160)), recipients=["Only one"])
    (copy,) = copies_of(alice, campaign)

    assert copy.startswith(b"\x89PNG")
    assert trace(alice, campaign, copy)["best_match"]["recipient"] == "Only one"


def test_a_copy_that_is_larger_than_its_original_can_be_traced(
    alice: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = png_bytes(landscape(200, 160))
    campaign = create(alice, photo, recipients=["Only one"])
    (copy,) = copies_of(alice, campaign)
    assert len(photo) < len(copy) < 2 * len(photo)
    strict = backend.settings.model_copy(update={"max_upload_bytes": len(photo)})
    monkeypatch.setitem(backend.__dict__, "settings", strict)

    assert error_of(alice.post("/v1/files", files={"file": copy})) == "too_large"
    assert trace(alice, campaign, copy)["best_match"]["recipient"] == "Only one"


def test_pictures_without_a_mark_blame_nobody(alice: TestClient) -> None:
    campaign = create(alice)
    other_campaign = create(alice)

    for innocent in (PICTURE, jpeg_bytes(landscape(seed=5)), copies_of(alice, other_campaign)[0]):
        result = trace(alice, campaign, innocent)
        assert result["summary"] == "No reliable match."
        assert result["best_match"] is None
        assert result["false_match_probability"] is None
        assert max(map(max, result["evidence"])) == 0


def test_blended_copies_name_everybody_involved(alice: TestClient) -> None:
    campaign = create(alice)
    first, second = (pixels_of(copy) for copy in copies_of(alice, campaign)[:2])
    blend = jpeg_bytes(Image.fromarray(((first + second) / 2).round().astype(np.uint8)))

    result = trace(alice, campaign, blend)

    named = {match["recipient"] for match in [result["best_match"], *result["other_matches"]]}
    assert named == {"Finance team, Amit", "Law firm"}
    assert result["summary"].startswith("This was blended from the copies of ")


def test_traces_are_kept_with_the_campaign(alice: TestClient, backend: Backend) -> None:
    campaign = create(alice)
    result = trace(alice, campaign, copies_of(alice, campaign)[2])
    trace(alice, campaign, PICTURE)

    traces = alice.get(f"/v1/campaigns/{campaign['id']}/traces").json()["items"]

    assert [entry["details"]["summary"] for entry in traces] == [
        "No reliable match.",
        "This was made from the copy of ../../etc/passwd.",
    ]
    assert traces[1]["details"] == result
    assert len(traces[1]["suspect_sha256"]) == 64


@pytest.mark.parametrize(
    "change",
    [
        {"recipients": []},
        {"recipients": ["Same", "Same"]},
        {"recipients": ["Same", " Same "]},
        {"recipients": [""]},
        {"recipients": ["x" * 201]},
        {"recipients": [str(number) for number in range(101)]},
        {"name": " "},
    ],
)
def test_unclear_campaigns_are_refused(alice: TestClient, change: dict[str, Any]) -> None:
    body = {"name": "Q3 report", "file_id": upload(alice, PICTURE), "recipients": ["A"]} | change

    response = alice.post("/v1/campaigns", json=body)

    assert (response.status_code, error_of(response)) == (422, "invalid_request")


def test_a_campaign_that_would_take_too_long_is_refused(
    alice: TestClient, backend: Backend
) -> None:
    file_id = upload(alice, PICTURE)
    with backend.sessions.begin() as session:
        session.execute(update(File).values(width=8000, height=6000))
    body = {"name": "Big", "file_id": file_id, "recipients": [str(n) for n in range(100)]}

    response = alice.post("/v1/campaigns", json=body)

    assert (response.status_code, error_of(response)) == (422, "too_much_work")


def test_a_picture_that_cannot_hide_a_mark_fails_the_campaign(alice: TestClient) -> None:
    created = create(alice, png_bytes(Image.new("RGB", (300, 200), "white")))

    job = alice.get(f"/v1/jobs/{created['job_id']}").json()
    assert (job["status"], job["error"]["code"]) == ("failed", "unmarkable_image")
    path = f"/v1/campaigns/{created['id']}"
    assert alice.get(path).json()["status"] == "failed"
    assert error_of(alice.get(f"{path}/copies")) == "campaign_failed"
    assert error_of(alice.post(f"{path}/trace", files={"file": PICTURE})) == "campaign_failed"
    assert alice.delete(path).status_code == 204


def test_nothing_is_left_of_a_deleted_campaign(alice: TestClient, backend: Backend) -> None:
    campaign = create(alice)
    copy = copies_of(alice, campaign)[0]
    trace(alice, campaign, copy)
    with backend.sessions.begin() as session:
        original = session.query(Campaign).one().original
        keys = [r.marked_file.storage_key for r in session.query(Recipient) if r.marked_file]
    uploads = {file["id"] for file in _files(backend)} - _files_of(backend)

    assert alice.delete(f"/v1/campaigns/{campaign['id']}").status_code == 204

    for path in ("", "/copies", "/traces"):
        gone = alice.get(f"/v1/campaigns/{campaign['id']}{path}")
        assert error_of(gone) == "not_found"
    for key in (original.storage_key, *keys):
        with pytest.raises(Exception, match="NoSuchKey"):
            backend.storage.get(key)
    left = everything_in(backend)
    assert "Law firm" not in left
    assert "Q3 report" not in left
    # The jobs stay for the statistics, but without anything that was in them.
    with backend.sessions.begin() as session:
        assert {(job.type, job.status, job.result) for job in session.query(Job)} == {
            ("mark", "done", None),
            ("trace", "done", None),
        }
    # What was uploaded separately stays until it expires, and the audit log stays for good.
    assert {file["id"] for file in _files(backend)} == uploads
    assert "campaign.deleted" in left


def _files(backend: Backend) -> list[dict[str, Any]]:
    with backend.sessions.begin() as session:
        return [{"id": file.id} for file in session.query(File)]


def _files_of(backend: Backend) -> set[UUID]:
    with backend.sessions.begin() as session:
        campaign = session.query(Campaign).one()
        copies = {recipient.marked_file_id for recipient in campaign.recipients}
        return {campaign.original_file_id} | {copy for copy in copies if copy}


def test_the_original_of_a_campaign_cannot_be_deleted_alone(
    alice: TestClient, backend: Backend
) -> None:
    campaign = create(alice)
    copy = copies_of(alice, campaign)[1]
    uploads = [file["id"] for file in _files(backend) if file["id"] not in _files_of(backend)]
    with backend.sessions.begin() as session:
        original_id = session.query(Campaign).one().original_file_id

    refused = alice.delete(f"/v1/files/{original_id}")
    assert (refused.status_code, error_of(refused)) == (409, "in_use")
    # The campaign has an original of its own, so the uploaded file is no longer needed.
    for file_id in uploads:
        assert alice.delete(f"/v1/files/{file_id}").status_code == 204
    assert trace(alice, campaign, copy)["best_match"]["recipient"] == "Law firm"


def test_tracing_works_after_the_copies_have_expired(alice: TestClient, backend: Backend) -> None:
    campaign = create(alice)
    copies = copies_of(alice, campaign)
    details = alice.get(f"/v1/campaigns/{campaign['id']}").json()

    assert (
        alice.delete(f"/v1/files/{details['recipients'][0]['marked_file_id']}").status_code == 204
    )

    expired = alice.get(f"/v1/campaigns/{campaign['id']}/copies")
    assert (expired.status_code, error_of(expired)) == (410, "copies_expired")
    assert trace(alice, campaign, copies[0])["best_match"]["recipient"] == RECIPIENTS[0]


def test_nobody_reaches_the_campaigns_of_others(alice: TestClient, bob: TestClient) -> None:
    campaign = create(alice)
    file_id = upload(alice, PICTURE)

    for method, path in (
        ("GET", ""),
        ("GET", "/copies"),
        ("GET", "/traces"),
        ("DELETE", ""),
        ("POST", "/trace"),
    ):
        leak = {"file": PICTURE} if method == "POST" else None
        others = bob.request(method, f"/v1/campaigns/{campaign['id']}{path}", files=leak)
        unknown = bob.request(method, f"/v1/campaigns/{uuid4()}{path}", files=leak)
        assert others.status_code == unknown.status_code == 404
        assert others.json() == unknown.json()
    assert bob.get("/v1/campaigns").json()["items"] == []
    body = {"name": "Mine", "file_id": file_id, "recipients": ["Bob"]}
    assert error_of(bob.post("/v1/campaigns", json=body)) == "not_found"
    assert alice.get(f"/v1/campaigns/{campaign['id']}").status_code == 200


def test_campaign_keys_are_encrypted_and_tied_to_their_campaign(
    alice: TestClient, backend: Backend
) -> None:
    create(alice)
    create(alice)
    with backend.sessions.begin() as session:
        first, second = session.query(Campaign).all()

    keys = [
        backend.keys.unseal(campaign.sealed_key, Campaign.key_label(campaign.id))
        for campaign in (first, second)
    ]

    assert len({*keys}) == 2
    assert all(len(key) == 32 for key in keys)
    assert keys[0].hex() not in everything_in(backend)
    with pytest.raises(InvalidTag):
        backend.keys.unseal(first.sealed_key, Campaign.key_label(second.id))


def test_repeated_requests_create_one_campaign_and_one_trace(alice: TestClient) -> None:
    body = {"name": "Q3", "file_id": upload(alice, PICTURE), "recipients": ["A", "B"]}
    headers = {"Idempotency-Key": "launch"}
    first, second = (alice.post("/v1/campaigns", json=body, headers=headers) for _ in range(2))
    assert first.json() == second.json()
    assert len(alice.get("/v1/campaigns").json()["items"]) == 1

    path, headers = f"/v1/campaigns/{first.json()['id']}/trace", {"Idempotency-Key": "leak"}
    leak = copies_of(alice, first.json())[1]
    jobs = [alice.post(path, files={"file": leak}, headers=headers).json() for _ in range(2)]
    assert jobs[0] == jobs[1]
    other = alice.post(path, files={"file": PICTURE}, headers=headers)
    assert (other.status_code, error_of(other)) == (422, "idempotency_key_reused")
    assert len(alice.get(f"/v1/campaigns/{first.json()['id']}/traces").json()["items"]) == 1


def test_a_campaign_can_be_deleted_while_its_copies_are_made(
    alice: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting: list[UUID] = []
    monkeypatch.setattr("service.queue.send", lambda _, job_id, __: waiting.append(job_id))
    campaign = create(alice)
    path = f"/v1/campaigns/{campaign['id']}"
    assert error_of(alice.get(f"{path}/copies")) == "not_ready"
    assert error_of(alice.post(f"{path}/trace", files={"file": PICTURE})) == "not_ready"

    def delete_first(*_: object) -> None:
        if alice.get(path).status_code == 200:
            alice.delete(path)

    monkeypatch.setattr("service.worker.campaigns.check_copy", delete_first)
    run(backend, waiting[0])

    assert error_of(alice.get(path)) == "not_found"
    assert len(_files(backend)) == 1  # Only the upload, which will expire.
    job = alice.get(f"/v1/jobs/{campaign['job_id']}").json()
    assert (job["status"], job["error"]["code"]) == ("failed", "campaign_gone")


def test_a_job_of_a_deleted_campaign_ends_quietly(
    alice: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The campaign may vanish between starting the job and loading the campaign."""
    monkeypatch.setattr(backend.keys, "unseal", lambda *_: bytes(32))
    monkeypatch.setattr("service.worker.campaigns.Original", lambda _: None)
    job = Job(owner_id=uuid4(), type=JobType.MARK, campaign_id=uuid4())

    with pytest.raises(ServiceError, match="deleted in the meantime"):
        mark_copies(backend, job)


def test_a_campaign_needs_a_jpeg_or_png(alice: TestClient) -> None:
    buffer = io.BytesIO()
    landscape(100, 80).save(buffer, "WEBP")
    body = {"name": "Q3", "file_id": upload(alice, buffer.getvalue()), "recipients": ["A"]}

    assert error_of(alice.post("/v1/campaigns", json=body)) == "unsuitable_image"
    assert error_of(alice.post("/v1/analyze", json={"file_id": body["file_id"]})) == (
        "unsuitable_image"
    )
