"""Put what the engine found into words and numbers.

This knows nothing about accounts or databases, because the page without a server uses it, too.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from engine.detect.analysis import Report
from engine.watermark.tracing import Score, Trace

# The formula often gives far smaller numbers. But at some point, a mix-up of files or a stolen
# copy becomes more likely than chance, and the number would promise more than it can keep.
SMALLEST_PROBABILITY = 1e-12


@dataclass(frozen=True)
class Person:
    """Somebody who got a copy."""

    id: str
    label: str


def describe_trace(result: Trace, people: Mapping[int, Person]) -> dict[str, Any]:
    """Say whose copies a leak was made from. The people are listed by the number of their mark."""

    def describe(score: Score) -> dict[str, Any]:
        person = people[score.mark_id]
        return {
            "recipient": person.label,
            "recipient_id": person.id,
            "score": _share(score.strength),
        }

    matches = [describe(score) for score in result.matches]
    others = [score for score in result.scores if not score.is_match]
    risk = result.matches[0].false_match_probability if matches else None
    return {
        "summary": _summary([match["recipient"] for match in matches]),
        "best_match": matches[0] if matches else None,
        "other_matches": matches[1:],
        "runner_up_score": _share(others[0].strength) if others else None,
        "false_match_probability": None if risk is None else max(risk, SMALLEST_PROBABILITY),
        "visible": _share(result.visible),
        # Rows of a coarse grid over the original, so that a page can show where the mark was found.
        "evidence": [[_share(place) for place in row] for row in result.evidence.tolist()],
        "scores": [
            {"recipient": people[score.mark_id].label, "score": _share(score.strength)}
            for score in result.scores
        ],
    }


def describe_analysis(report: Report) -> dict[str, Any]:
    return {
        "suspicion": report.suspicion,
        "checks": [
            {"name": check.name, "suspicion": check.suspicion, "finding": check.finding}
            for check in report.checks
        ],
    }


def _share(value: float) -> float:
    return round(min(max(value, 0.0), 1.0), 2)


def _summary(labels: list[str]) -> str:
    if not labels:
        return "No reliable match."
    if len(labels) == 1:
        return f"This was made from the copy of {labels[0]}."
    return f"This was blended from the copies of {', '.join(labels[:-1])} and {labels[-1]}."
