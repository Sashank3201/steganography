"""The jobs around leak tracing."""

from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from engine.watermark.marks import Original
from engine.watermark.tracing import check_copy, trace
from service import files
from service.backend import Backend
from service.db.models import Campaign, File, Job, Recipient, TraceResult
from service.errors import ServiceError
from service.worker.reports import Person, describe_trace
from service.worker.stego import load


def mark_copies(backend: Backend, job: Job) -> dict[str, Any]:
    campaign, key = _open_campaign(backend, job.campaign_id)
    original = Original(load(backend, campaign.original_file_id))
    for recipient in campaign.recipients:
        mark_id = int.from_bytes(recipient.mark)
        copy = original.copy(key, mark_id)
        check_copy(original, copy, key, mark_id)
        file = files.add(backend, job.owner_id, copy, backend.settings.copy_lifetime)
        with backend.sessions.begin() as session:
            still_there = session.scalar(
                update(Recipient)
                .where(Recipient.id == recipient.id)
                .values(marked_file_id=file.id)
                .returning(Recipient.id)
            )
        if still_there is None:
            files.remove(backend, [file])
            raise _campaign_gone()
    return {"copies": len(campaign.recipients)}


def trace_leak(backend: Backend, job: Job) -> dict[str, Any]:
    campaign, key = _open_campaign(backend, job.campaign_id)
    people = {
        int.from_bytes(recipient.mark): Person(str(recipient.id), recipient.label)
        for recipient in campaign.recipients
    }
    leak = load(backend, job.input_file_id)
    result = trace(Original(load(backend, campaign.original_file_id)), leak, key, list(people))

    details = describe_trace(result, people)
    best = details["best_match"]
    with backend.sessions.begin() as session:
        suspect = session.get(File, job.input_file_id)
        session.add(
            TraceResult(
                campaign_id=campaign.id,
                suspect_file_id=suspect.id if suspect else None,
                suspect_sha256=suspect.sha256 if suspect else "",
                best_recipient_id=UUID(best["recipient_id"]) if best else None,
                score=best["score"] if best else None,
                false_match_probability=details["false_match_probability"],
                details=details,
            )
        )
    return details


def _open_campaign(backend: Backend, campaign_id: UUID | None) -> tuple[Campaign, bytes]:
    """Load a campaign with its recipients, and decrypt its key."""
    with backend.sessions.begin() as session:
        campaign = session.scalar(
            select(Campaign)
            .where(Campaign.id == campaign_id)
            .options(selectinload(Campaign.recipients))
        )
    if campaign is None:
        raise _campaign_gone()
    return campaign, backend.keys.unseal(campaign.sealed_key, Campaign.key_label(campaign.id))


def _campaign_gone() -> ServiceError:
    return ServiceError(410, "campaign_gone", "The campaign was deleted in the meantime.")
