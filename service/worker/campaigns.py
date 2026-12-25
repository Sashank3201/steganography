"""The jobs around leak tracing."""

from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from engine.watermark.marks import Original
from engine.watermark.tracing import Score, check_copy, trace
from service import files
from service.backend import Backend
from service.db.models import Campaign, File, Job, Recipient, TraceResult
from service.errors import ServiceError
from service.worker.stego import load

# The formula often gives far smaller numbers. But at some point, a mix-up of files or a stolen
# copy becomes more likely than chance, and the number would promise more than it can keep.
_SMALLEST_PROBABILITY = 1e-12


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
    recipients = {int.from_bytes(recipient.mark): recipient for recipient in campaign.recipients}
    leak = load(backend, job.input_file_id)
    result = trace(Original(load(backend, campaign.original_file_id)), leak, key, list(recipients))

    matches = [_describe(recipients[score.mark_id], score) for score in result.matches]
    others = [score for score in result.scores if not score.is_match]
    best = result.matches[0] if matches else None
    details = {
        "summary": _summary([match["recipient"] for match in matches]),
        "best_match": matches[0] if matches else None,
        "other_matches": matches[1:],
        "runner_up_score": _share(others[0].strength) if others else None,
        "false_match_probability": (
            max(best.false_match_probability, _SMALLEST_PROBABILITY) if best else None
        ),
        "visible": _share(result.visible),
        "scores": [
            {"recipient": recipients[score.mark_id].label, "score": _share(score.strength)}
            for score in result.scores
        ],
    }
    with backend.sessions.begin() as session:
        suspect = session.get(File, job.input_file_id)
        session.add(
            TraceResult(
                campaign_id=campaign.id,
                suspect_file_id=suspect.id if suspect else None,
                suspect_sha256=suspect.sha256 if suspect else "",
                best_recipient_id=recipients[best.mark_id].id if best else None,
                score=_share(best.strength) if best else None,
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


def _describe(recipient: Recipient, score: Score) -> dict[str, Any]:
    return {
        "recipient": recipient.label,
        "recipient_id": str(recipient.id),
        "score": _share(score.strength),
    }


def _share(value: float) -> float:
    return round(min(max(value, 0.0), 1.0), 2)


def _summary(labels: list[str]) -> str:
    if not labels:
        return "No reliable match."
    if len(labels) == 1:
        return f"This was made from the copy of {labels[0]}."
    return f"This was blended from the copies of {', '.join(labels[:-1])} and {labels[-1]}."
