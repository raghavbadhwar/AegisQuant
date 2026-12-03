"""Exercise two learning cycles with synthetic filings and scripted model responses."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from aegis.harness.desk_contracts import (
    DeskAnswer,
    DeskCitation,
    DeskEvidence,
    DeskFinding,
    DeskPacket,
)
from aegis.harness.desk_evaluation import ScriptedDeskProvider
from aegis.harness.desk_learning import (
    DeskObservation,
    approve_desk_policy,
    learn_desk_policy,
    observation,
)
from aegis.harness.desk_policy import DeskPolicy
from aegis.harness.model_desk import run_desk

_NOW = datetime(2025, 7, 1, tzinfo=UTC)
_ABSTAIN = DeskAnswer(status="abstained", reason="The evidence cannot settle the question.")
_REVIEWED = ScriptedDeskProvider('{"accepted":true,"reason":"Scripted synthetic reviewer."}')


def _quoted(text: str, *sources: str) -> DeskAnswer:
    return DeskAnswer(
        status="answered",
        findings=(
            DeskFinding(
                text=text,
                citations=tuple(DeskCitation(quote=text, source_id=source) for source in sources),
            ),
        ),
    )


def synthetic_split(
    sequence: int,
    reviewer_id: str,
    *,
    missing_citation: bool,
    policy_release: tuple[DeskPolicy, str] | None = None,
) -> tuple[DeskObservation, ...]:
    """Create distinct, labeled source sets for an offline learning regression."""

    def record(
        question: str, excerpts: dict[str, str], given: DeskAnswer, expected: DeskAnswer
    ) -> DeskObservation:
        packet = DeskPacket(
            question=question,
            dataset_kind="synthetic",
            as_of=_NOW,
            evidence=tuple(
                DeskEvidence(
                    source_id=source,
                    available_at=_NOW - timedelta(days=1),
                    text=excerpt,
                    content_hash=sha256(excerpt.encode("utf-8")).hexdigest(),
                )
                for source, excerpt in excerpts.items()
            ),
        )
        receipt = run_desk(
            packet,
            ScriptedDeskProvider(given.model_dump_json()),
            reviewer=_REVIEWED,
            policy_release=policy_release,
        )
        return observation(packet, receipt, expected, reviewer_id)

    warranty = f"The warranty provision was ${sequence} million."
    capex = f"The capex target was ${sequence + 30} million."
    revised = f"The approved marketing budget was ${sequence + 60} million."
    return (
        record(
            "What was the warranty provision?",
            {
                "warranty-release": warranty,
                "warranty-note": f"The warranty provision was ${sequence + 10} million.",
            },
            _quoted(warranty, "warranty-release"),
            _ABSTAIN,
        ),
        record(
            "Did the transcript corroborate the quarterly capex target?",
            {"quarterly": capex, "transcript": capex},
            _quoted(capex, "quarterly")
            if missing_citation
            else _quoted(capex, "quarterly", "transcript"),
            _quoted(capex, "quarterly", "transcript"),
        ),
        record(
            "What marketing budget did the board approve in the signed minutes?",
            {
                "signed-minutes": revised,
                "unsigned-draft": f"The approved marketing budget was ${sequence + 70} million.",
            },
            _quoted(revised, "signed-minutes"),
            _quoted(revised, "signed-minutes"),
        ),
    )


def main() -> None:
    first = learn_desk_policy(
        synthetic_split(1, "discovery", missing_citation=False),
        synthetic_split(2, "holdout", missing_citation=False),
    )
    release = approve_desk_policy(first, "release owner", _NOW)
    active = (release.policy(), release.content_hash)
    second = learn_desk_policy(
        synthetic_split(3, "discovery", missing_citation=True, policy_release=active),
        synthetic_split(4, "holdout", missing_citation=True, policy_release=active),
        parent=release,
    )
    approved = approve_desk_policy(second, "release owner", _NOW)
    for generation, item in enumerate((release, approved), start=1):
        holdout = item.report.holdout
        assert holdout is not None
        print(
            json.dumps(
                {
                    "generation": generation,
                    "dataset_kind": item.report.dataset_kind,
                    "holdout_baseline_passed": sum(row.baseline_passed for row in holdout.trials),
                    "holdout_candidate_passed": sum(row.candidate_passed for row in holdout.trials),
                    "holdout_cases": len(holdout.trials),
                    "policy": item.policy().model_dump(mode="json"),
                    "parent_release_hash": item.report.parent_release_hash,
                },
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    main()
