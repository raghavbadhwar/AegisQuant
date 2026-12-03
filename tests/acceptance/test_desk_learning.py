from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aegis.contracts import canonical_json
from aegis.harness.desk_evaluation import ScriptedDeskProvider
from aegis.harness.desk_learning import (
    DeskLearningReport,
    DeskRelease,
    approve_desk_policy,
    configured_desk_policy,
    learn_desk_policy,
    observation,
)
from aegis.harness.desk_learning_demo import synthetic_split
from aegis.harness.desk_provider import DeskModelProvider
from aegis.harness.model_desk import DeskReceipt, run_configured_desk, run_desk, verify_desk_receipt
from apps.model_desk import main

_NOW = datetime(2025, 7, 1, tzinfo=UTC)


def test_second_generation_keeps_scoped_guard_and_learns_matching_citations() -> None:
    report = learn_desk_policy(
        synthetic_split(1, "analyst", missing_citation=False),
        synthetic_split(2, "evaluator", missing_citation=False),
    )
    assert report.passes()
    generic = next(probe for probe in report.discovery if probe.policy.abstain_on_amount_conflict)
    assert any(row.baseline_passed and not row.candidate_passed for row in generic.trials)
    first = approve_desk_policy(report, "approver", _NOW)
    assert len(first.policy().conflict_contexts) == 1
    discovery = synthetic_split(
        3, "analyst", missing_citation=True, policy_release=(first.policy(), first.content_hash)
    )
    assert discovery[0].receipt.status == "abstained"
    assert discovery[0].receipt.policy_application is not None
    assert discovery[0].receipt.policy_application.reviewed_proposal.status == "answered"
    second_report = learn_desk_policy(
        discovery, synthetic_split(4, "evaluator", missing_citation=True), parent=first
    )
    release = approve_desk_policy(second_report, "approver", _NOW)
    assert second_report.parent_release_hash == first.content_hash
    assert release.policy().conflict_contexts == first.policy().conflict_contexts
    assert release.policy().cite_matching_sources

    record = discovery[1]
    updated = run_desk(
        record.packet,
        ScriptedDeskProvider(record.receipt.answer.model_dump_json()),
        reviewer=ScriptedDeskProvider('{"accepted":true,"reason":"Synthetic evaluation."}'),
        policy_release=(release.policy(), release.content_hash),
    )
    verify_desk_receipt(updated, record.packet)
    assert updated.answer == record.reference
    assert updated.policy_application is not None
    assert updated.policy_application.release_hash == release.content_hash


def test_reused_evidence_and_nonindependent_reviews_fail() -> None:
    discovery = synthetic_split(1, "analyst", missing_citation=False)
    holdout = synthetic_split(2, "evaluator", missing_citation=False)
    with pytest.raises(ValueError, match="disjoint evidence"):
        learn_desk_policy(discovery, synthetic_split(1, "evaluator", missing_citation=False))
    with pytest.raises(ValueError, match="independent reviewers"):
        learn_desk_policy(discovery, synthetic_split(2, "analyst", missing_citation=False))
    release = approve_desk_policy(learn_desk_policy(discovery, holdout), "approver", _NOW)
    with pytest.raises(ValueError, match="earlier release"):
        learn_desk_policy(
            synthetic_split(3, "analyst", missing_citation=True), holdout, parent=release
        )


def test_no_holdout_gain_blocks_release_even_if_discovery_improves() -> None:
    discovery = synthetic_split(1, "analyst", missing_citation=False)
    fresh_holdout = synthetic_split(2, "evaluator", missing_citation=False)
    first = fresh_holdout[0]
    # The first candidate's abstention would remove a valid answer in the holdout.
    replaced = observation(first.packet, first.receipt, first.receipt.answer, first.reviewer_id)
    proper_abstention = synthetic_split(3, "evaluator", missing_citation=False)[0]
    report = learn_desk_policy(discovery, (replaced, proper_abstention, *fresh_holdout[1:]))
    assert report.holdout is not None
    assert any(row.candidate_passed and not row.baseline_passed for row in report.holdout.trials)
    assert not report.passes()
    with pytest.raises(ValueError, match="no clean improvement"):
        approve_desk_policy(report, "approver", _NOW)


def test_learning_cli_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    split_paths: list[list[str]] = []
    for sequence, labeler in ((1, "analyst"), (2, "evaluator")):
        paths = []
        for index, row in enumerate(synthetic_split(sequence, labeler, missing_citation=False)):
            prefix = tmp_path / f"{sequence}-{index}"
            packet = prefix.with_suffix(".packet.json")
            receipt = prefix.with_suffix(".receipt.json")
            reference = prefix.with_suffix(".reference.json")
            notes = prefix.with_suffix(".observation.json")
            packet.write_text(canonical_json(row.packet), encoding="utf-8")
            # Old receipts have no policy_application field.
            payload = row.receipt.model_dump_json(exclude={"policy_application"})
            receipt.write_text(payload, encoding="utf-8")
            verify_desk_receipt(DeskReceipt.model_validate_json(payload), row.packet)
            reference.write_text(canonical_json(row.reference), encoding="utf-8")
            assert (
                main(
                    [
                        "observe",
                        "--packet",
                        str(packet),
                        "--receipt",
                        str(receipt),
                        "--reference",
                        str(reference),
                        "--reviewer",
                        labeler,
                        "--out",
                        str(notes),
                    ]
                )
                == 0
            )
            paths.append(str(notes))
        split_paths.append(paths)
    report = tmp_path / "report.json"
    assert (
        main(
            [
                "evolve",
                "--discovery",
                *split_paths[0],
                "--holdout",
                *split_paths[1],
                "--out",
                str(report),
            ]
        )
        == 0
    )
    parsed = DeskLearningReport.model_validate_json(report.read_bytes())
    assert parsed.passes()
    release_path = tmp_path / "release.json"
    with pytest.raises(SystemExit) as denied:
        main(
            [
                "approve",
                "--report",
                str(report),
                "--approver",
                "evaluator",
                "--out",
                str(release_path),
            ]
        )
    assert denied.value.code == 2
    assert not release_path.exists()
    assert (
        main(
            [
                "approve",
                "--report",
                str(report),
                "--approver",
                "operator",
                "--out",
                str(release_path),
            ]
        )
        == 0
    )
    release = DeskRelease.model_validate_json(release_path.read_bytes())
    monkeypatch.setenv("AEGIS_DESK_POLICY_RELEASE", str(release_path))
    assert configured_desk_policy("synthetic") == (release.policy(), release.content_hash)
    with pytest.raises(ValueError, match="different dataset kind"):
        configured_desk_policy("archived")

    case = synthetic_split(3, "analyst", missing_citation=False)[0]
    analyst = ScriptedDeskProvider(case.receipt.answer.model_dump_json())
    reviewer = ScriptedDeskProvider('{"accepted":true,"reason":"Synthetic evaluation."}')
    monkeypatch.setattr(
        DeskModelProvider,
        "from_env",
        lambda settings=None: analyst if settings is None else reviewer,
    )
    monkeypatch.setenv("AEGIS_DESK_REVIEWER_MODEL", "scripted-reviewer")
    configured = run_configured_desk(case.packet)
    assert configured.status == "abstained"
    assert configured.policy_application is not None
    assert configured.policy_application.release_hash == release.content_hash
    verify_desk_receipt(configured, case.packet)

    payload = json.loads(release_path.read_text(encoding="utf-8"))
    payload["approver_id"] = "Changed"
    release_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        configured_desk_policy("synthetic")
    failure = run_configured_desk(case.packet)
    assert failure.error == "policy_configuration"
    assert not failure.attempts
