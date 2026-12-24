"""The jobs around hidden messages."""

import base64
from typing import Any
from uuid import UUID

from engine.detect.analysis import analyze
from engine.stego import Mode, capacity, embed, extract
from service import files
from service.backend import Backend
from service.db.models import File, Job
from service.errors import ServiceError


def load(backend: Backend, file_id: UUID | None) -> bytes:
    with backend.sessions.begin() as session:
        file = session.get(File, file_id) if file_id else None
    if file is None:
        raise ServiceError(410, "file_gone", "The image was deleted before the job started.")
    return backend.storage.get(file.storage_key)


def _take_secrets(backend: Backend, job: Job) -> dict[str, str]:
    secrets = backend.vault.take(job.id)
    if secrets is None:
        message = "The password was not kept long enough. Send the request again."
        raise ServiceError(410, "password_gone", message)
    return secrets


def measure_capacity(backend: Backend, job: Job) -> dict[str, Any]:
    image = load(backend, job.input_file_id)
    return {mode.value: size for mode, size in capacity(image).items()}


def embed_message(backend: Backend, job: Job) -> dict[str, Any]:
    secrets = _take_secrets(backend, job)
    image = load(backend, job.input_file_id)
    message = base64.b64decode(secrets["message_base64"])
    stego = embed(image, message, secrets["password"], Mode(job.options["mode"]))
    file = files.add(backend, job.owner_id, stego, backend.settings.file_lifetime)
    return {"file_id": str(file.id)}


def extract_message(backend: Backend, job: Job) -> dict[str, Any]:
    secrets = _take_secrets(backend, job)
    message = extract(load(backend, job.input_file_id), secrets["password"])
    encoded = {"message_base64": base64.b64encode(message).decode()}
    backend.vault.put(job.id, encoded, backend.settings.message_lifetime)
    return {}  # The API adds the message when it is picked up. It is never stored.


def analyze_image(backend: Backend, job: Job) -> dict[str, Any]:
    report = analyze(load(backend, job.input_file_id))
    return {
        "suspicion": report.suspicion,
        "checks": [
            {"name": check.name, "suspicion": check.suspicion, "finding": check.finding}
            for check in report.checks
        ],
    }
