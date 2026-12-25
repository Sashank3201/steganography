"""Upload images and download results."""

from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from engine.errors import CarrierError
from service import files
from service.api.common import ERRORS, AccountDep, BackendDep, IpDep, owned, record
from service.api.schemas import FileAnswer
from service.api.uploads import UPLOAD_DOCS, UploadDep
from service.backend import Backend
from service.db.models import File
from service.errors import ServiceError, from_engine

router = APIRouter(prefix="/v1/files", tags=["Files"], responses=ERRORS)


def save(backend: Backend, owner_id: UUID, content: bytes, limit: int) -> File:
    """Store an uploaded image, or refuse it."""
    if len(content) > limit:
        raise ServiceError(413, "too_large", f"The limit is {limit:,} bytes.")
    try:
        return files.add(backend, owner_id, content, backend.settings.file_lifetime)
    except CarrierError as error:
        raise from_engine(error) from None


@router.post("", status_code=201, openapi_extra=UPLOAD_DOCS)
def upload_file(
    content: UploadDep, account: AccountDep, backend: BackendDep, ip: IpDep
) -> FileAnswer:
    """Upload a JPEG or PNG image. It is deleted after a day."""
    saved = save(backend, account.id, content, backend.settings.max_upload_bytes)
    with backend.sessions.begin() as session:
        record(session, "file.uploaded", ip, account.id, saved)
    return FileAnswer.model_validate(saved)


@router.get("/{file_id}")
def get_file(file_id: UUID, account: AccountDep, backend: BackendDep) -> FileAnswer:
    """Show what is known about a file."""
    with backend.sessions.begin() as session:
        return FileAnswer.model_validate(owned(session, File, file_id, account))


@router.get("/{file_id}/content", response_class=StreamingResponse)
def download_file(file_id: UUID, account: AccountDep, backend: BackendDep) -> StreamingResponse:
    """Download the image itself."""
    with backend.sessions.begin() as session:
        file = owned(session, File, file_id, account)
    name = f"{file.id}.{files.EXTENSIONS[file.mime_type]}"
    return StreamingResponse(
        backend.storage.stream(file.storage_key),
        media_type=file.mime_type,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Content-Length": str(file.size_bytes),
        },
    )


@router.delete("/{file_id}", status_code=204)
def delete_file(file_id: UUID, account: AccountDep, backend: BackendDep, ip: IpDep) -> None:
    """Delete a file now instead of waiting until it expires."""
    with backend.sessions.begin() as session:
        file = owned(session, File, file_id, account)
        if file.expires_at is None:
            message = "This file belongs to a campaign. Delete the campaign instead."
            raise ServiceError(409, "in_use", message)
        record(session, "file.deleted", ip, account.id, file)
    files.remove(backend, [file])
