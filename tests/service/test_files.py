import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from PIL import Image

from service import files
from service.backend import Backend
from service.db.models import File
from tests.images import noise_png, png_bytes
from tests.jpegs import jpeg_bytes, scene
from tests.service.conftest import error_of, upload

PHOTO = jpeg_bytes(scene(160, 120))


def test_an_uploaded_image_can_be_downloaded_until_it_is_deleted(alice: TestClient) -> None:
    created = alice.post("/v1/files", files={"file": ("../../etc/passwd", PHOTO, "text/html")})

    assert created.status_code == 201
    file = created.json()
    # The name and type that the client claims are ignored.
    assert file["mime_type"] == "image/jpeg"
    assert (file["width"], file["height"], file["size_bytes"]) == (160, 120, len(PHOTO))
    assert file["sha256"] == hashlib.sha256(PHOTO).hexdigest()
    lifetime = datetime.fromisoformat(file["expires_at"]) - datetime.now(UTC)
    assert timedelta(hours=23) < lifetime <= timedelta(hours=24)
    assert alice.get(f"/v1/files/{file['id']}").json() == file

    download = alice.get(f"/v1/files/{file['id']}/content")
    assert download.content == PHOTO
    assert download.headers["Content-Type"] == "image/jpeg"
    assert download.headers["Content-Disposition"] == f'attachment; filename="{file["id"]}.jpg"'

    assert alice.delete(f"/v1/files/{file['id']}").status_code == 204
    assert error_of(alice.get(f"/v1/files/{file['id']}")) == "not_found"
    assert error_of(alice.get(f"/v1/files/{file['id']}/content")) == "not_found"
    assert error_of(alice.delete(f"/v1/files/{file['id']}")) == "not_found"


@pytest.mark.parametrize(
    "content",
    [b"", b"<script>alert(1)</script>", b"GIF89a" + bytes(50), PHOTO[:10]],
    ids=["empty", "script", "gif", "cut off"],
)
def test_other_files_are_refused_whatever_they_claim_to_be(
    alice: TestClient, content: bytes
) -> None:
    response = alice.post("/v1/files", files={"file": ("photo.jpg", content, "image/jpeg")})

    assert (response.status_code, error_of(response)) == (422, "unsuitable_image")


def test_a_small_file_that_claims_to_be_a_giant_image_is_refused(alice: TestClient) -> None:
    bomb = png_bytes(Image.new("1", (20_000, 20_000)))
    assert len(bomb) < 100_000

    response = alice.post("/v1/files", files={"file": bomb})

    assert (response.status_code, error_of(response)) == (422, "unsuitable_image")
    assert "too large" in response.json()["error"]["message"]


def test_uploads_are_limited_in_size(alice: TestClient, backend: Backend) -> None:
    for size in (backend.settings.max_upload_bytes + 1, backend.settings.max_upload_bytes * 2):
        response = alice.post("/v1/files", files={"file": bytes(size)})
        assert (response.status_code, error_of(response)) == (413, "too_large")


def test_an_account_cannot_fill_up_the_storage(
    alice: TestClient, bob: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    few = backend.settings.model_copy(update={"max_account_bytes": int(2.5 * len(PHOTO))})
    monkeypatch.setitem(backend.__dict__, "settings", few)

    first = upload(alice, PHOTO)
    upload(alice, PHOTO)

    full = alice.post("/v1/files", files={"file": PHOTO})
    assert (full.status_code, error_of(full)) == (409, "storage_full")
    upload(bob, PHOTO)
    alice.delete(f"/v1/files/{first}")
    upload(alice, PHOTO)


def test_nobody_reaches_the_files_of_others(alice: TestClient, bob: TestClient) -> None:
    file_id = upload(alice, PHOTO)

    for method, path in (("GET", ""), ("GET", "/content"), ("DELETE", "")):
        others = bob.request(method, f"/v1/files/{file_id}{path}")
        unknown = bob.request(method, f"/v1/files/{uuid4()}{path}")
        assert others.status_code == unknown.status_code == 404
        assert others.json() == unknown.json()
    assert alice.get(f"/v1/files/{file_id}/content").content == PHOTO


def test_files_need_an_account(client: TestClient) -> None:
    assert client.post("/v1/files", files={"file": PHOTO}).status_code == 401
    assert client.get(f"/v1/files/{uuid4()}/content").status_code == 401


def test_a_file_is_on_record_before_it_is_stored(
    alice: TestClient, backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the service stops halfway, the file is known and will be cleaned up."""

    def crash(key: str, content: bytes) -> None:
        put(key, content)
        raise ClientError({"Error": {}}, "PutObject")

    put = backend.storage.put
    monkeypatch.setattr(backend.storage, "put", crash)

    response = alice.post("/v1/files", files={"file": PHOTO})

    assert (response.status_code, error_of(response)) == (503, "unavailable")
    with backend.sessions.begin() as session:
        (file,) = session.query(File).all()
    assert file.expires_at is not None
    assert file.expires_at < datetime.now(UTC) + timedelta(minutes=15)
    files.remove(backend, [file])
    with pytest.raises(ClientError):
        backend.storage.get(file.storage_key)


def test_png_files_work_too(alice: TestClient) -> None:
    file_id = upload(alice, noise_png())

    assert alice.get(f"/v1/files/{file_id}").json()["mime_type"] == "image/png"
