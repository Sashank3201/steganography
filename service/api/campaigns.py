"""Give everybody a copy of their own, and find out later whose copy was leaked."""

import io
import os
import re
import secrets
import zipfile
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from engine.crypto import KEY_SIZE, MARK_ID_SIZE
from service import files, queue
from service.api import jobs
from service.api.common import (
    ERRORS,
    AccountDep,
    BackendDep,
    IpDep,
    PagingDep,
    owned,
    page,
    record,
)
from service.api.files import save
from service.api.once import AttemptDep, answer_once
from service.api.schemas import (
    CampaignAnswer,
    CampaignRequest,
    CampaignSummary,
    JobAnswer,
    Json,
    NewCampaignAnswer,
    Page,
    TraceAnswer,
)
from service.api.uploads import UPLOAD_DOCS, UploadDep
from service.backend import Backend
from service.db.models import (
    Campaign,
    CampaignStatus,
    File,
    Job,
    JobStatus,
    JobType,
    Recipient,
    TraceResult,
)
from service.errors import ServiceError

router = APIRouter(prefix="/v1/campaigns", tags=["Leak tracing"], responses=ERRORS)

# Pixels times recipients. A worker needs a few minutes for this much.
_MOST_WORK = 2_000_000_000
_MOST_WORK_FOR_GUESTS = 100_000_000


@router.post("", status_code=202)
def create_campaign(
    body: CampaignRequest, account: AccountDep, backend: BackendDep, ip: IpDep, attempt: AttemptDep
) -> NewCampaignAnswer:
    """Make an invisibly marked copy of an image for every recipient.

    Please tell the recipients that their copies are marked. It is fair, and it prevents leaks.
    """
    with backend.sessions.begin() as session:
        file = owned(session, File, body.file_id, account)
    if file.mime_type not in files.CARRIERS:
        raise ServiceError(422, "unsuitable_image", "Only JPEG and PNG images can be marked.")
    most_work = _MOST_WORK_FOR_GUESTS if account.is_guest else _MOST_WORK
    if file.width * file.height * len(body.recipients) > most_work:
        message = "This image is too large for so many recipients. Shrink it, or split the list."
        raise ServiceError(422, "too_much_work", message)
    # Tracing will need the original for as long as the campaign exists, so it gets one of its own.
    # That one only becomes permanent in the same step that creates the campaign.
    content = backend.storage.get(file.storage_key)
    original = files.add(backend, account.id, content, timedelta(hours=1))

    def create(session: Session) -> NewCampaignAnswer:
        campaign_id = uuid4()
        campaign = Campaign(
            id=campaign_id,
            owner_id=account.id,
            name=body.name,
            original_file_id=original.id,
            sealed_key=backend.keys.seal(
                secrets.token_bytes(KEY_SIZE), Campaign.key_label(campaign_id)
            ),
            recipients=[
                Recipient(position=position, label=label, mark=os.urandom(MARK_ID_SIZE))
                for position, label in enumerate(body.recipients)
            ],
        )
        session.execute(update(File).where(File.id == original.id).values(expires_at=None))
        session.add(campaign)
        session.flush()
        session.refresh(campaign)
        job = Job(
            owner_id=account.id,
            type=JobType.MARK,
            campaign_id=campaign.id,
            input_file_id=original.id,
        )
        jobs.add(backend, session, account, ip, job)
        record(session, "campaign.created", ip, account.id, campaign)
        answer = CampaignAnswer.model_validate(campaign)
        return NewCampaignAnswer(**answer.model_dump(), job_id=job.id)

    created = answer_once(backend, account, attempt, NewCampaignAnswer, create)
    queue.send(backend.queue, created.job_id, JobType.MARK)
    return created


@router.get("", response_model=Page[CampaignSummary])
def list_campaigns(account: AccountDep, backend: BackendDep, paging: PagingDep) -> Json:
    """List your campaigns, newest first."""
    with backend.sessions.begin() as session:
        query = select(Campaign).where(Campaign.owner_id == account.id)
        return page(session, query, Campaign, paging)


@router.get("/{campaign_id}")
def get_campaign(campaign_id: UUID, account: AccountDep, backend: BackendDep) -> CampaignAnswer:
    """Show a campaign and its recipients."""
    with backend.sessions.begin() as session:
        return CampaignAnswer.model_validate(owned(session, Campaign, campaign_id, account))


@router.delete("/{campaign_id}", status_code=204)
def delete_campaign(campaign_id: UUID, account: AccountDep, backend: BackendDep, ip: IpDep) -> None:
    """Delete a campaign with everything in it. Its copies can never be traced again."""
    with backend.sessions.begin() as session:
        campaign = owned(session, Campaign, campaign_id, account)
        copies = [recipient.marked_file for recipient in campaign.recipients]
        belongings = [campaign.original, *(copy for copy in copies if copy)]
        record(session, "campaign.deleted", ip, account.id, campaign)
        # Its jobs stay for the statistics, but nothing of what they found.
        of_campaign = update(Job).where(Job.campaign_id == campaign.id)
        session.execute(of_campaign.values(result=None))
        session.execute(
            of_campaign.where(Job.finished_at.is_(None)).values(
                status=JobStatus.FAILED,
                error={"code": "campaign_gone", "message": "The campaign was deleted."},
                finished_at=func.now(),
            )
        )
        session.delete(campaign)
        # If the service stops before the files are gone, upkeep deletes them as expired.
        ids = [file.id for file in belongings]
        now = datetime.now(UTC)
        session.execute(update(File).where(File.id.in_(ids)).values(expires_at=now))
    files.remove(backend, belongings)


@router.get("/{campaign_id}/copies", response_class=StreamingResponse)
def download_copies(
    campaign_id: UUID, account: AccountDep, backend: BackendDep, ip: IpDep
) -> StreamingResponse:
    """Download all marked copies as one ZIP file. They are deleted from the server after a week."""
    with backend.sessions.begin() as session:
        campaign = owned(session, Campaign, campaign_id, account)
        _check_ready(campaign)
        copies = [
            (_file_name(recipient), recipient.marked_file)
            for recipient in campaign.recipients
            if recipient.marked_file
        ]
        if len(copies) < len(campaign.recipients):
            message = "The copies have expired. Tracing still works."
            raise ServiceError(410, "copies_expired", message)
        record(session, "campaign.downloaded", ip, account.id, campaign)
    return StreamingResponse(
        _zip(backend, copies),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{campaign.id}.zip"'},
    )


@router.post("/{campaign_id}/trace", status_code=202, openapi_extra=UPLOAD_DOCS)
def trace_leak(
    campaign_id: UUID,
    content: UploadDep,
    account: AccountDep,
    backend: BackendDep,
    ip: IpDep,
    attempt: AttemptDep,
) -> JobAnswer:
    """Upload a leaked image (JPEG, PNG or WebP) and find out whose copy it was made from.

    It may be recompressed, cropped, resized, rotated or a screenshot. The result names a copy,
    not a culprit: that copy may have been stolen from its recipient.
    """
    with backend.sessions.begin() as session:
        _check_ready(owned(session, Campaign, campaign_id, account))
    # A marked copy can be a good deal larger than its original, especially a page as PNG.
    suspect = save(backend, account.id, content, 2 * backend.settings.max_upload_bytes)
    job = Job(
        owner_id=account.id,
        type=JobType.TRACE,
        campaign_id=campaign_id,
        input_file_id=suspect.id,
    )
    answer = jobs.start(backend, account, ip, attempt and attempt.with_file(content), job)
    if answer.id != job.id:  # A repeated request. The first one already brought the file.
        files.remove(backend, [suspect])
    return answer


@router.get("/{campaign_id}/traces", response_model=Page[TraceAnswer])
def list_traces(
    campaign_id: UUID, account: AccountDep, backend: BackendDep, paging: PagingDep
) -> Json:
    """List all leaks that were traced in this campaign, newest first."""
    with backend.sessions.begin() as session:
        campaign = owned(session, Campaign, campaign_id, account)
        query = select(TraceResult).where(TraceResult.campaign_id == campaign.id)
        return page(session, query, TraceResult, paging)


def _check_ready(campaign: Campaign) -> None:
    if campaign.status == CampaignStatus.PREPARING:
        raise ServiceError(409, "not_ready", "The copies are still being made.")
    if campaign.status == CampaignStatus.FAILED:
        message = "The copies could not be made. The job says why."
        raise ServiceError(409, "campaign_failed", message)


def _file_name(recipient: Recipient) -> str:
    """Name a copy after its recipient, without anything that has a meaning in a path."""
    label = re.sub(r"[^\w .,()+-]", "_", recipient.label)[:80].strip(" .")
    extension = files.EXTENSIONS[recipient.marked_file.mime_type] if recipient.marked_file else ""
    return f"{recipient.position + 1:03} {label}.{extension}"


class _Outbox(io.RawIOBase):
    """Collects what is written to it until somebody takes it."""

    def __init__(self) -> None:
        self._chunks: list[bytes] = []

    def write(self, data: Any) -> int:
        self._chunks.append(bytes(data))
        return len(self._chunks[-1])

    def take(self) -> bytes:
        content = b"".join(self._chunks)
        self._chunks.clear()
        return content


def _zip(backend: Backend, copies: Sequence[tuple[str, File]]) -> Iterator[bytes]:
    """Build a ZIP file while it is being sent, so that only one copy is in memory at a time."""
    outbox = _Outbox()
    with zipfile.ZipFile(outbox, "w", zipfile.ZIP_STORED) as archive:  # Images hardly compress.
        for name, file in copies:
            archive.writestr(name, backend.storage.get(file.storage_key))
            yield outbox.take()
    yield outbox.take()
