from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest

from aegis.harness.desk_contracts import (
    DeskAnswer,
    DeskCitation,
    DeskEvidence,
    DeskFinding,
    DeskPacket,
    DeskReview,
)
from aegis.harness.desk_evaluation import ScriptedDeskProvider
from aegis.harness.desk_qualification import (
    QualificationCase,
    QualificationManifest,
    QualificationOutcome,
    QualificationSuite,
    qualify_desk,
)
from aegis.harness.model_desk import run_desk
from aegis.quant_research.hashing import build_hashed

_AS_OF = datetime(2025, 8, 7, 19, tzinfo=UTC)
_MAIN = "Financials:Inventory"
_NOTE = "Note:Inventory"
_OTHER = "Call:Inventory"
_MIRROR = "Transcript:Inventory"
_FINDING = "Quarter-end inventory was $84 million."
_SCOPE = "The balance excludes supplier-owned consignment stock."
_TIMING = "The count covered goods received through June 30."
_DISTRIBUTION = "Three warehouses submitted cycle counts."
_DISTRACTOR = "The insurance policy renewed in May."
_PARTIAL = "The balance excludes supplier-owned"
_NOTE_TEXT = f"{_DISTRACTOR} {_SCOPE} {_TIMING}"


def _answer(*citations: tuple[str, str]) -> DeskAnswer:
    return DeskAnswer(
        status="answered",
        findings=(
            DeskFinding(
                text=_FINDING,
                citations=(
                    DeskCitation(source_id=_MAIN, quote=_FINDING),
                    *(DeskCitation(source_id=source, quote=quote) for source, quote in citations),
                ),
            ),
        ),
    )


def _suite(reference: DeskAnswer, **sources: str) -> QualificationSuite:
    packet = DeskPacket(
        question="What was the quarter-end inventory?",
        as_of=_AS_OF,
        dataset_kind="synthetic",
        evidence=tuple(
            DeskEvidence(
                source_id=source_id,
                available_at=_AS_OF,
                text=excerpt,
                content_hash=hashlib.sha256(excerpt.encode()).hexdigest(),
            )
            for source_id, excerpt in sources.items()
        ),
    )
    case = build_hashed(
        QualificationCase,
        case_id="inventory-scope",
        packet=packet,
        reference=reference,
        reviewer_id="independent-synthetic-reviewer",
    )
    return build_hashed(
        QualificationSuite,
        suite_id="required-inventory-passages",
        dataset_kind="synthetic",
        cases=(case,),
    )


def _captured_route(suite: QualificationSuite, answer: DeskAnswer) -> QualificationManifest:
    case = suite.cases[0]
    review = DeskReview(accepted=True, reason="All quotes are verbatim in the synthetic packet.")
    receipt = run_desk(
        case.packet,
        ScriptedDeskProvider(answer.model_dump_json()),
        reviewer=ScriptedDeskProvider(review.model_dump_json()),
    )
    assert receipt.answer == answer
    return build_hashed(
        QualificationManifest,
        route_id="captured",
        outcomes=(QualificationOutcome(case_id=case.case_id, receipt=receipt),),
    )


@pytest.mark.parametrize(
    ("candidate", "missing"),
    [
        pytest.param(((_NOTE, _SCOPE), (_NOTE, _TIMING), (_OTHER, _DISTRIBUTION)), (), id="exact"),
        pytest.param(
            ((_NOTE, _NOTE_TEXT), (_OTHER, _DISTRIBUTION)), (), id="encloses-both-passages"
        ),
        pytest.param(
            ((_NOTE, _DISTRACTOR), (_OTHER, _DISTRIBUTION)), (_NOTE,), id="unrelated-same-source"
        ),
        pytest.param(
            ((_NOTE, _PARTIAL), (_NOTE, _TIMING), (_OTHER, _DISTRIBUTION)),
            (_NOTE,),
            id="partial",
        ),
        pytest.param(
            ((_NOTE, _PARTIAL), (_NOTE, f"consignment stock. {_TIMING}"), (_OTHER, _DISTRIBUTION)),
            (_NOTE,),
            id="split",
        ),
        pytest.param(
            ((_NOTE, _DISTRACTOR), (_NOTE, _TIMING), (_MIRROR, _SCOPE)),
            (_NOTE, _OTHER),
            id="required-quote-on-wrong-source",
        ),
        pytest.param(
            ((_OTHER, _DISTRACTOR), (_NOTE, _DISTRACTOR)),
            (_NOTE, _OTHER),
            id="deduplicated-reference-order",
        ),
    ],
)
def test_captured_route_requires_each_reference_passage(
    candidate: tuple[tuple[str, str], ...], missing: tuple[str, ...]
) -> None:
    suite = _suite(
        _answer((_NOTE, _SCOPE), (_NOTE, _TIMING), (_OTHER, _DISTRIBUTION)),
        **{
            _MAIN: _FINDING,
            _NOTE: _NOTE_TEXT,
            _OTHER: f"{_DISTRIBUTION} {_DISTRACTOR}",
            _MIRROR: _SCOPE,
        },
    )
    captured = _captured_route(suite, _answer(*candidate))

    report = qualify_desk(suite, "deterministic", captured)
    pair = report.cases[0]
    assert pair.right.missing_source_ids == missing
    assert pair.right.missing_findings == pair.right.unsupported_findings == ()
    assert pair.right.outcome == ("incomplete" if missing else "exact_match")
    assert pair.change == ("unchanged" if missing else "improved")
    assert pair.right.usage.model_attempts == 2
    assert report.right.overall.correct_cases == int(not missing)


def test_matching_passage_on_a_different_finding_does_not_count() -> None:
    scope = DeskFinding(text=_SCOPE, citations=(DeskCitation(source_id=_NOTE, quote=_SCOPE),))
    reference = DeskAnswer(status="answered", findings=(*_answer((_NOTE, _SCOPE)).findings, scope))
    candidate = DeskAnswer(
        status="answered", findings=(*_answer((_NOTE, _DISTRACTOR)).findings, scope)
    )
    suite = _suite(reference, **{_MAIN: _FINDING, _NOTE: _NOTE_TEXT})
    captured = _captured_route(suite, candidate)

    scored = qualify_desk(suite, "deterministic", captured).cases[0].right
    assert scored.missing_findings == scored.unsupported_findings == ()
    assert scored.missing_source_ids == (_NOTE,)
    assert scored.outcome == "incomplete"


def test_deterministic_route_cannot_substitute_lone_sentence_for_full_passage() -> None:
    excerpt = f"{_FINDING} {_SCOPE}"
    reference = DeskAnswer(
        status="answered",
        findings=(
            DeskFinding(
                text=_FINDING,
                citations=(DeskCitation(source_id=_MAIN, quote=excerpt),),
            ),
        ),
    )
    suite = _suite(reference, **{_MAIN: excerpt})
    captured = _captured_route(suite, reference)

    report = qualify_desk(suite, captured, "deterministic")
    pair = report.cases[0]
    assert pair.left.outcome == "exact_match"
    assert pair.right.missing_findings == pair.right.unsupported_findings == ()
    assert pair.right.missing_source_ids == (_MAIN,)
    assert pair.right.outcome == "incomplete"
    assert pair.change == "regressed"
    assert pair.right.usage.model_attempts == 0
