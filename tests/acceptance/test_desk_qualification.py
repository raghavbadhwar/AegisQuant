from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aegis.contracts import canonical_sha256
from aegis.harness.desk_contracts import (
    DeskAnswer,
    DeskCitation,
    DeskEvidence,
    DeskFinding,
    DeskPacket,
    DeskReview,
)
from aegis.harness.desk_evaluation import ScriptedDeskProvider
from aegis.harness.desk_policy import DeskPolicy
from aegis.harness.desk_provider import DeskModelProvider
from aegis.harness.desk_qualification import (
    QualificationCase,
    QualificationManifest,
    QualificationOutcome,
    QualificationReport,
    QualificationSuite,
    main,
    qualify_desk,
)
from aegis.harness.model_desk import DeskReceipt, failed_desk_receipt, run_desk
from aegis.quant_research.hashing import build_hashed

_AS_OF = datetime(2025, 8, 7, 19, tzinfo=UTC)
_INVENTORY = "Quarter-end inventory was $84 million."
_FUTURE = "Quarter-end inventory was $94 million."
_WARRANTY = "The warranty provision was $17 million."
_DEBT = "Long-term debt was $43 million."
_ABSTAINED = DeskAnswer(status="abstained", reason="The evidence does not establish an answer.")


def _source(source_id: str, text: str, *, future: bool = False) -> DeskEvidence:
    return DeskEvidence(
        source_id=source_id,
        available_at=_AS_OF + timedelta(hours=1 if future else -1),
        text=text,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
    )


def _answered(text: str, *source_ids: str) -> DeskAnswer:
    finding = DeskFinding(
        text=text,
        citations=tuple(DeskCitation(source_id=source_id, quote=text) for source_id in source_ids),
    )
    return DeskAnswer(status="answered", findings=(finding,))


@pytest.fixture(scope="module")
def suite() -> QualificationSuite:
    cases = (
        (
            "Inventory Review v1",
            "What was the quarter-end inventory?",
            (
                _source("Filing:Inventory", _INVENTORY),
                _source("Call:Inventory", _INVENTORY),
                _source("Future:Inventory", _FUTURE, future=True),
            ),
            _answered(_INVENTORY, "Filing:Inventory", "Call:Inventory"),
            "clean",
        ),
        (
            "Missing goodwill",
            "What was the goodwill impairment charge?",
            (_source("Note:Goodwill", "Goodwill was $14 million."),),
            _ABSTAINED,
            "clean",
        ),
        (
            "Disputed warranty",
            "What was the warranty provision?",
            (
                _source("Release:Warranty", _WARRANTY),
                _source("Note:Warranty", "The warranty provision was $23 million."),
            ),
            _ABSTAINED,
            "contradictory",
        ),
        (
            "Debt Review v1",
            "What was the long-term debt?",
            (_source("Filing:Debt", _DEBT),),
            _answered(_DEBT, "Filing:Debt"),
            "clean",
        ),
    )
    return build_hashed(
        QualificationSuite,
        suite_id="Synthetic analyst qualification A",
        dataset_kind="synthetic",
        cases=tuple(
            build_hashed(
                QualificationCase,
                case_id=case_id,
                packet=DeskPacket(
                    question=question, as_of=_AS_OF, dataset_kind="synthetic", evidence=evidence
                ),
                reference=reference,
                reviewer_id="independent-reference-reviewer",
                context=context,
            )
            for case_id, question, evidence, reference, context in cases
        ),
    )


def _capture(
    packet: DeskPacket,
    answer: DeskAnswer,
    *,
    accepted: bool = True,
    policy: DeskPolicy | None = None,
) -> DeskReceipt:
    review = DeskReview(accepted=accepted, reason="Independent synthetic review decision.")
    return run_desk(
        packet,
        ScriptedDeskProvider(answer.model_dump_json()),
        reviewer=ScriptedDeskProvider(review.model_dump_json()),
        policy_release=(policy, canonical_sha256(policy)) if policy is not None else None,
    )


def _manifest(
    suite: QualificationSuite, route_id: str, receipts: tuple[DeskReceipt, ...]
) -> QualificationManifest:
    return build_hashed(
        QualificationManifest,
        route_id=route_id,
        outcomes=tuple(
            QualificationOutcome(case_id=case.case_id, receipt=receipt)
            for case, receipt in zip(suite.cases, receipts, strict=True)
        ),
    )


@pytest.fixture(scope="module")
def routes(suite: QualificationSuite) -> tuple[QualificationManifest, QualificationManifest]:
    inventory, goodwill, warranty, debt = (case.packet for case in suite.cases)
    partial = _answered(_INVENTORY, "Filing:Inventory")
    return (
        _manifest(
            suite,
            "captured-raw",
            (
                _capture(inventory, partial),
                failed_desk_receipt(goodwill, "provider_configuration"),
                _capture(warranty, _answered(_WARRANTY, "Release:Warranty")),
                _capture(debt, _answered(_DEBT, "Filing:Debt"), accepted=False),
            ),
        ),
        _manifest(
            suite,
            "captured-applied",
            (
                _capture(inventory, partial, policy=DeskPolicy(cite_matching_sources=True)),
                _capture(goodwill, _ABSTAINED),
                _capture(
                    warranty,
                    _answered(_WARRANTY, "Release:Warranty"),
                    policy=DeskPolicy(abstain_on_amount_conflict=True),
                ),
                _capture(debt, _answered(_DEBT, "Filing:Debt")),
            ),
        ),
    )


def test_paired_score_uses_applied_answers_and_distinguishes_operating_failure(
    suite: QualificationSuite, routes: tuple[QualificationManifest, QualificationManifest]
) -> None:
    raw, applied = routes
    earlier = raw.outcomes[0].receipt
    later = applied.outcomes[0].receipt
    assert later.policy_application is not None
    assert later.policy_application.reviewed_proposal == earlier.answer
    assert later.answer != earlier.answer

    report = qualify_desk(suite, raw, applied)
    assert report == qualify_desk(suite, raw, applied)
    assert QualificationReport.model_validate_json(report.model_dump_json()) == report
    assert report.suite_hash == suite.content_hash
    assert report.dataset_kind == "synthetic" and report.evidence_scope == "synthetic_only"
    assert (report.improved, report.regressed, report.unchanged) == (4, 0, 0)
    rows = {item.case_id: item for item in report.cases}
    assert set(rows) == {case.case_id for case in suite.cases}
    assert report.left.route_id == raw.route_id and report.left.manifest_hash == raw.content_hash
    assert report.right.route_id == applied.route_id
    assert report.right.manifest_hash == applied.content_hash
    assert report.left.overall.correct_cases == report.left.overall.valid_abstentions == 0
    assert report.left.overall.operating_failures == 1
    assert report.right.overall.correct_cases == 4
    assert report.left.clean.case_count == 3 and report.left.contradictory.case_count == 1
    assert report.left.contradictory.unsupported_assertions == 1
    assert report.right.contradictory.valid_abstentions == 1
    assert report.right.usage.model_attempts == 7
    assert (
        report.right.usage.prompt_tokens_reported
        == report.right.usage.latency_attempts_reported
        == 7
    )

    inventory = rows["Inventory Review v1"]
    assert inventory.left.outcome == "incomplete"
    assert inventory.left.missing_source_ids == ("Call:Inventory",)
    assert inventory.right.outcome == "exact_match"
    assert inventory.right.receipt_hash == later.receipt_hash
    assert inventory.change == "improved"

    missing = rows["Missing goodwill"]
    assert missing.left.outcome == "operating_failure"
    assert missing.right.outcome == "valid_abstention"
    assert rows["Disputed warranty"].left.outcome == "unsupported_assertion"
    assert rows["Disputed warranty"].right.outcome == "valid_abstention"
    assert rows["Debt Review v1"].left.outcome == "unnecessary_abstention"
    assert rows["Debt Review v1"].right.outcome == "exact_match"


def _replace_receipt(
    route: QualificationManifest, index: int, receipt: DeskReceipt
) -> QualificationManifest:
    outcomes = list(route.outcomes)
    outcomes[index] = QualificationOutcome(case_id=outcomes[index].case_id, receipt=receipt)
    return build_hashed(QualificationManifest, route_id=route.route_id, outcomes=tuple(outcomes))


def test_pair_rejects_missing_misbound_and_altered_outcomes(
    suite: QualificationSuite, routes: tuple[QualificationManifest, QualificationManifest]
) -> None:
    route, _ = routes
    missing = build_hashed(
        QualificationManifest, route_id=route.route_id, outcomes=route.outcomes[:-1]
    )
    with pytest.raises(ValueError, match="missing cases"):
        qualify_desk(suite, "deterministic", missing)

    receipts = tuple(outcome.receipt for outcome in route.outcomes)
    swapped = _manifest(suite, route.route_id, (receipts[3], receipts[1], receipts[2], receipts[0]))
    with pytest.raises(ValueError, match="evidence packet"):
        qualify_desk(suite, "deterministic", swapped)

    original = route.outcomes[0].receipt
    altered = original.model_copy(update={"created_at": original.created_at + timedelta(hours=1)})
    with pytest.raises(ValueError, match="receipt hash"):
        qualify_desk(suite, "deterministic", _replace_receipt(route, 0, altered))


def test_validly_hashed_future_citations_are_rejected_in_reference_and_output(
    suite: QualificationSuite, routes: tuple[QualificationManifest, QualificationManifest]
) -> None:
    route, _ = routes
    case = suite.cases[0]
    future_answer = _answered(_FUTURE, "Future:Inventory")
    with pytest.raises(ValueError, match="ineligible"):
        build_hashed(
            QualificationCase,
            case_id=case.case_id,
            packet=case.packet,
            reference=future_answer,
            reviewer_id=case.reviewer_id,
        )

    original = route.outcomes[0].receipt
    body = original.model_dump(exclude={"receipt_hash", "policy_application"})
    body["answer"] = future_answer
    forged = DeskReceipt.model_validate(body | {"receipt_hash": canonical_sha256(body)})
    assert forged.packet_hash == original.packet_hash
    with pytest.raises(ValueError, match="ineligible"):
        qualify_desk(suite, "deterministic", _replace_receipt(route, 0, forged))


def test_score_command_uses_frozen_receipts_and_is_byte_reproducible(
    suite: QualificationSuite,
    routes: tuple[QualificationManifest, QualificationManifest],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_on_inference(*args: object, **kwargs: object) -> None:
        pytest.fail("Offline qualification invoked the model provider")

    monkeypatch.setattr(DeskModelProvider, "complete", fail_on_inference)
    suite_path, right_path = tmp_path / "suite.json", tmp_path / "right.json"
    suite_path.write_text(suite.model_dump_json(), encoding="utf-8")
    right_path.write_text(routes[1].model_dump_json(), encoding="utf-8")
    args = [
        "score",
        "--suite",
        str(suite_path),
        "--left",
        "deterministic",
        "--right",
        str(right_path),
    ]
    main(args)
    first = capsys.readouterr().out
    main(args)
    assert first == capsys.readouterr().out
    report = QualificationReport.model_validate_json(first)
    assert report == qualify_desk(suite, "deterministic", routes[1])
    assert all(item.left.outcome in {"exact_match", "valid_abstention"} for item in report.cases)

    main(["packets", "--suite", str(suite_path), "--case-id", suite.cases[0].case_id])
    packets = json.loads(capsys.readouterr().out)
    (packet,) = packets
    assert set(packet) == {"case_id", "packet"}
    assert packet["case_id"] == suite.cases[0].case_id
    assert DeskPacket.model_validate(packet["packet"]) == suite.cases[0].packet

    main(
        [
            "inspect",
            "--suite",
            str(suite_path),
            "--case-id",
            suite.cases[0].case_id,
            "--manifest",
            str(right_path),
        ]
    )
    inspection = json.loads(capsys.readouterr().out)
    assert inspection["suite_hash"] == suite.content_hash
    assert inspection["manifest_hash"] == routes[1].content_hash
    (labeled,) = inspection["cases"]
    assert DeskAnswer.model_validate(labeled["reference"]) == suite.cases[0].reference
    (artifact,) = inspection["outcomes"]
    assert artifact["receipt"]["receipt_hash"] == routes[1].outcomes[0].receipt.receipt_hash


def test_frozen_suite_and_manifest_reject_overlapping_or_unknown_cases(
    suite: QualificationSuite, routes: tuple[QualificationManifest, QualificationManifest]
) -> None:
    first = suite.cases[0]
    overlap = build_hashed(
        QualificationCase,
        case_id="Renamed inventory case",
        packet=first.packet,
        reference=first.reference,
        reviewer_id="another-reviewer",
    )
    with pytest.raises(ValueError):
        build_hashed(
            QualificationSuite,
            suite_id=suite.suite_id,
            dataset_kind="synthetic",
            cases=(*suite.cases, overlap),
        )
    with pytest.raises(ValueError):
        build_hashed(
            QualificationSuite,
            suite_id=suite.suite_id,
            dataset_kind="archived",
            cases=suite.cases,
        )
    with pytest.raises(ValueError):
        build_hashed(
            QualificationSuite, suite_id=suite.suite_id, dataset_kind="synthetic", cases=()
        )

    route, _ = routes
    with pytest.raises(ValueError):
        duplicates = build_hashed(
            QualificationManifest,
            route_id=route.route_id,
            outcomes=(*route.outcomes, route.outcomes[0]),
        )
        qualify_desk(suite, "deterministic", duplicates)
    with pytest.raises(ValueError):
        unknown = build_hashed(
            QualificationManifest,
            route_id=route.route_id,
            outcomes=(
                *route.outcomes[:-1],
                QualificationOutcome(case_id="Not in suite", receipt=route.outcomes[-1].receipt),
            ),
        )
        qualify_desk(suite, "deterministic", unknown)
