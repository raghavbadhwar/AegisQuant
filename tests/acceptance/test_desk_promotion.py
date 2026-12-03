"""Exercise archived policy publication and activation through the operator CLI."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aegis.contracts import RunMode, canonical_json, canonical_sha256
from aegis.harness.desk_contracts import DeskPacket
from aegis.harness.desk_evaluation import ScriptedDeskProvider
from aegis.harness.desk_learning import (
    DeskLearningReport,
    DeskObservation,
    configured_desk_policy,
    observation,
)
from aegis.harness.desk_learning_demo import synthetic_split
from aegis.harness.desk_provider import DeskModelProvider, DeskModelResponse
from aegis.harness.model_desk import DeskReceipt, run_desk, verify_desk_receipt
from apps.model_desk import main

_NOW = datetime(2025, 7, 1, tzinfo=UTC)
_REVIEW = '{"accepted":true,"reason":"The scripted evidence supports the proposal."}'
_DISCOVERY_REVIEWER = "discovery researcher"
_HOLDOUT_REVIEWER = "holdout researcher"
_OPERATOR = "independent operator"


def _write_json(path: Path, value: object) -> Path:
    path.write_text(canonical_json(value) + "\n", encoding="utf-8")
    return path


def _archived_split(
    sequence: int, reviewer: str, *, missing_citation: bool
) -> tuple[DeskObservation, ...]:
    # Fixture bodies are scripted. Reissue receipts for the archived route so
    # neither the original packet hash nor source-availability checks are bypassed.
    archived = []
    for row in synthetic_split(sequence, reviewer, missing_citation=missing_citation):
        packet = DeskPacket.model_validate(row.packet.model_dump() | {"dataset_kind": "archived"})
        receipt = run_desk(
            packet,
            ScriptedDeskProvider(row.receipt.answer.model_dump_json()),
            reviewer=ScriptedDeskProvider(_REVIEW),
        )
        archived.append(observation(packet, receipt, row.reference, reviewer))
    return tuple(archived)


def _save_split(directory: Path, rows: tuple[DeskObservation, ...]) -> list[str]:
    directory.mkdir()
    return [
        str(_write_json(directory / f"observation-{index}.json", row))
        for index, row in enumerate(rows)
    ]


def _split_args(discovery: list[str], holdout: list[str]) -> list[str]:
    return ["--discovery", *discovery, "--holdout", *holdout]


def _approve_args(
    report: Path,
    out: Path,
    *,
    split_args: list[str] | None = None,
    parent: Path | None = None,
    approver: str = _OPERATOR,
) -> list[str]:
    args = ["approve", "--report", str(report), "--approver", approver, "--out", str(out)]
    if split_args is not None:
        args.extend(split_args)
    if parent is not None:
        args.extend(["--parent", str(parent)])
    return args


def _deny(args: list[str], out: Path) -> None:
    with pytest.raises(SystemExit) as denied:
        main(args)
    assert denied.value.code == 2
    assert not out.exists()


def _root_report(tmp_path: Path) -> tuple[Path, list[str], list[str]]:
    discovery = _save_split(
        tmp_path / "discovery", _archived_split(1, _DISCOVERY_REVIEWER, missing_citation=False)
    )
    holdout = _save_split(
        tmp_path / "holdout", _archived_split(2, _HOLDOUT_REVIEWER, missing_citation=False)
    )
    report = tmp_path / "root-report.json"
    assert main(["evolve", *_split_args(discovery, holdout), "--out", str(report)]) == 0
    return report, discovery, holdout


def _legacy_release(report: DeskLearningReport) -> dict[str, Any]:
    fields = {"report": report, "approver_id": _OPERATOR, "approved_at": _NOW}
    return fields | {"content_hash": canonical_sha256(fields)}


def _stop_network_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> ScriptedDeskProvider:
        pytest.fail("Policy learning and approval must use only the saved observations.")

    monkeypatch.setattr(DeskModelProvider, "from_env", forbidden)


def _script_configured_desk(monkeypatch: pytest.MonkeyPatch, proposal: DeskReceipt) -> list[str]:
    calls: list[str] = []

    class RecordedProvider(ScriptedDeskProvider):
        def __init__(self, role: str, reply: str) -> None:
            super().__init__(reply)
            self.role = role

        def complete(
            self, *, system: str, user: str, max_tokens: int = 384, mode: RunMode = "live_research"
        ) -> DeskModelResponse:
            calls.append(self.role)
            return super().complete(system=system, user=user, max_tokens=max_tokens, mode=mode)

    analyst = RecordedProvider("analyst", proposal.answer.model_dump_json())
    reviewer = RecordedProvider("reviewer", _REVIEW)
    monkeypatch.setattr(
        DeskModelProvider,
        "from_env",
        lambda settings=None: analyst if settings is None else reviewer,
    )
    monkeypatch.setenv("AEGIS_DESK_REVIEWER_MODEL", "scripted-reviewer")
    monkeypatch.delenv("AEGIS_DESK_RESPONSE_MODE", raising=False)
    return calls


def _run_configured(
    packet_path: Path, out: Path, packet: DeskPacket, *, result: int
) -> DeskReceipt:
    assert main(["run", "--packet", str(packet_path), "--out", str(out)]) == result
    receipt = DeskReceipt.model_validate_json(out.read_bytes())
    verify_desk_receipt(receipt, packet)
    return receipt


def test_archived_release_proves_both_generations_and_keeps_rollback_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stop_network_providers(monkeypatch)
    report, discovery, holdout = _root_report(tmp_path)
    original = _split_args(discovery, holdout)
    parent = tmp_path / "root-release.json"
    assert main(_approve_args(report, parent, split_args=original)) == 0
    parent_hash = json.loads(parent.read_bytes())["content_hash"]

    other_parent = tmp_path / "another-approved-root.json"
    assert (
        main(_approve_args(report, other_parent, split_args=original, approver="other operator"))
        == 0
    )
    assert json.loads(other_parent.read_bytes())["content_hash"] != parent_hash

    next_discovery = _save_split(
        tmp_path / "next-discovery", _archived_split(3, _DISCOVERY_REVIEWER, missing_citation=True)
    )
    next_holdout = _save_split(
        tmp_path / "next-holdout", _archived_split(4, _HOLDOUT_REVIEWER, missing_citation=True)
    )
    next_splits = _split_args(next_discovery, next_holdout)
    child_report = tmp_path / "child-report.json"
    assert main(["evolve", *next_splits, "--parent", str(parent), "--out", str(child_report)]) == 0
    assert (
        DeskLearningReport.model_validate_json(child_report.read_bytes()).parent_release_hash
        == parent_hash
    )

    denied = tmp_path / "denied.json"
    _deny(_approve_args(child_report, denied, split_args=next_splits), denied)
    _deny(_approve_args(child_report, denied, split_args=next_splits, parent=other_parent), denied)
    child = tmp_path / "child-release.json"
    assert main(_approve_args(child_report, child, split_args=next_splits, parent=parent)) == 0
    child_hash = json.loads(child.read_bytes())["content_hash"]

    # A published release is self-contained. Remove every original observation
    # and relocate the predecessor before activating the independently moved tip.
    for path in (*discovery, *holdout, *next_discovery, *next_holdout):
        Path(path).unlink()
    report.unlink()
    child_report.unlink()
    other_parent.unlink()
    (tmp_path / "rollback").mkdir()
    parent = parent.rename(tmp_path / "rollback" / "archive.json")
    (tmp_path / "active").mkdir()
    child = child.rename(tmp_path / "active" / "archive.json")

    example = _archived_split(5, "fixture reviewer", missing_citation=True)[1]
    packet_path = _write_json(tmp_path / "use-packet.json", example.packet)
    calls = _script_configured_desk(monkeypatch, example.receipt)

    monkeypatch.setenv("AEGIS_DESK_POLICY_RELEASE", str(child))
    child_policy, active_hash = configured_desk_policy("archived") or pytest.fail(
        "No active policy"
    )
    assert child_policy.cite_matching_sources and active_hash == child_hash
    active = _run_configured(packet_path, tmp_path / "active-run.json", example.packet, result=0)
    assert active.answer == example.reference
    assert active.policy_application is not None
    assert active.policy_application.release_hash == child_hash

    monkeypatch.setenv("AEGIS_DESK_POLICY_RELEASE", str(parent))
    parent_policy, rollback_hash = configured_desk_policy("archived") or pytest.fail(
        "No rollback policy"
    )
    assert not parent_policy.cite_matching_sources and rollback_hash == parent_hash
    assert parent_policy.conflict_contexts == child_policy.conflict_contexts
    rolled_back = _run_configured(
        packet_path, tmp_path / "rollback-run.json", example.packet, result=0
    )
    assert rolled_back.answer == example.receipt.answer
    assert rolled_back.policy_application is not None
    assert rolled_back.policy_application.release_hash == parent_hash
    assert calls == ["analyst", "reviewer", "analyst", "reviewer"]


def _rehashed_outcome(report: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    original_hash = report["content_hash"]
    trial = next(trial for trial in report["holdout"]["trials"] if trial["baseline_passed"])
    assert trial["candidate_passed"]
    trial["baseline_passed"] = False
    report["content_hash"] = canonical_sha256(
        {key: value for key, value in report.items() if key != "content_hash"}
    )
    # The changed claim still looks like an admissible improvement absent replay.
    assert DeskLearningReport.model_validate_json(canonical_json(report)).passes()
    return original_hash, report


def _replace_report(value: Any, original_hash: str, altered: dict[str, Any]) -> Any:
    if isinstance(value, list):
        return [_replace_report(item, original_hash, altered) for item in value]
    if not isinstance(value, dict):
        return value
    if value.get("content_hash") == original_hash:
        return altered
    updated = {key: _replace_report(item, original_hash, altered) for key, item in value.items()}
    if updated != value and "content_hash" in updated:
        updated["content_hash"] = canonical_sha256(
            {key: item for key, item in updated.items() if key != "content_hash"}
        )
    return updated


def test_canonical_trial_changes_fail_replay_at_approval_and_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stop_network_providers(monkeypatch)
    report, discovery, holdout = _root_report(tmp_path)
    original_hash, altered = _rehashed_outcome(json.loads(report.read_bytes()))
    forged_report = _write_json(tmp_path / "changed-report.json", altered)
    splits = _split_args(discovery, holdout)
    denied = tmp_path / "denied.json"
    _deny(_approve_args(forged_report, denied, split_args=splits), denied)

    release = tmp_path / "approved.json"
    assert main(_approve_args(report, release, split_args=splits)) == 0
    original = json.loads(release.read_bytes())
    changed = _replace_report(original, original_hash, altered)
    assert changed["content_hash"] != original["content_hash"]
    forged_release = _write_json(tmp_path / "changed-release.json", changed)
    monkeypatch.setenv("AEGIS_DESK_POLICY_RELEASE", str(forged_release))
    with pytest.raises(ValueError):
        configured_desk_policy("archived")


def test_archived_approval_requires_both_splits_and_independent_reviewers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stop_network_providers(monkeypatch)
    report, discovery, holdout = _root_report(tmp_path)
    denied = tmp_path / "denied.json"
    _deny(_approve_args(report, denied), denied)
    _deny(_approve_args(report, denied, split_args=["--discovery", *discovery]), denied)
    _deny(_approve_args(report, denied, split_args=["--holdout", *holdout]), denied)
    _deny(
        _approve_args(
            report, denied, split_args=_split_args(discovery, holdout), approver=_HOLDOUT_REVIEWER
        ),
        denied,
    )

    same_evidence = _save_split(
        tmp_path / "same-evidence", _archived_split(1, _HOLDOUT_REVIEWER, missing_citation=False)
    )
    _deny(_approve_args(report, denied, split_args=_split_args(discovery, same_evidence)), denied)


def test_legacy_archived_release_cannot_activate_or_seed_a_new_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stop_network_providers(monkeypatch)
    report, discovery, holdout = _root_report(tmp_path)
    prior = DeskLearningReport.model_validate_json(report.read_bytes())
    legacy = _write_json(tmp_path / "only-report-release.json", _legacy_release(prior))
    following_discovery = _save_split(
        tmp_path / "next-discovery", _archived_split(3, _DISCOVERY_REVIEWER, missing_citation=True)
    )
    following_holdout = _save_split(
        tmp_path / "next-holdout", _archived_split(4, _HOLDOUT_REVIEWER, missing_citation=True)
    )

    monkeypatch.setenv("AEGIS_DESK_POLICY_RELEASE", str(legacy))
    example = _archived_split(5, "fixture reviewer", missing_citation=True)[1]
    packet_path = _write_json(tmp_path / "run-packet.json", example.packet)
    calls = _script_configured_desk(monkeypatch, example.receipt)
    rejected = _run_configured(packet_path, tmp_path / "denied-run.json", example.packet, result=1)
    assert rejected.error == "policy_configuration" and rejected.attempts == ()
    assert not calls

    denied = tmp_path / "denied-report.json"
    _deny(
        [
            "evolve",
            *_split_args(following_discovery, following_holdout),
            "--parent",
            str(legacy),
            "--out",
            str(denied),
        ],
        denied,
    )
    recovered = tmp_path / "recovered.json"
    assert main(_approve_args(report, recovered, split_args=_split_args(discovery, holdout))) == 0
    monkeypatch.setenv("AEGIS_DESK_POLICY_RELEASE", str(recovered))
    assert configured_desk_policy("archived") is not None
    assert not calls
