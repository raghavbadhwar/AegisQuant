"""Propose, probe, compose and approve bounded changes to the filing desk."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import AwareDatetime, StringConstraints, model_validator

from aegis.contracts.quant import FrozenContractModel, HashedContractModel
from aegis.harness.desk_contracts import DeskAnswer, DeskPacket, Digest, verify_desk_answer
from aegis.harness.desk_policy import (
    MAX_CONFLICT_CONTEXTS,
    DeskPolicy,
    apply_desk_policy,
    desk_conflict_contexts,
)
from aegis.harness.model_desk import DeskReceipt, verify_desk_receipt
from aegis.quant_research.hashing import build_hashed

if TYPE_CHECKING:
    from aegis.harness.desk_promotion import ArchivedDeskRelease

ReviewerId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Edit = Literal["abstain_on_amount_conflict", "cite_matching_sources"]
_EDITS: tuple[Edit, ...] = ("abstain_on_amount_conflict", "cite_matching_sources")


class DeskObservation(HashedContractModel):
    packet: DeskPacket
    receipt: DeskReceipt
    reference: DeskAnswer
    reviewer_id: ReviewerId

    @model_validator(mode="after")
    def verify_observation(self) -> DeskObservation:
        verify_desk_receipt(self.receipt, self.packet)
        verify_desk_answer(self.packet, self.reference)
        return self


class DeskTrial(FrozenContractModel):
    observation_hash: Digest
    baseline_passed: bool
    candidate_passed: bool


class DeskProbe(FrozenContractModel):
    policy: DeskPolicy
    trials: tuple[DeskTrial, ...]

    def passes(self) -> bool:
        return any(
            trial.candidate_passed and not trial.baseline_passed for trial in self.trials
        ) and all(not trial.baseline_passed or trial.candidate_passed for trial in self.trials)


class DeskLearningReport(HashedContractModel):
    dataset_kind: Literal["archived", "synthetic"]
    parent_release_hash: Digest | None
    baseline: DeskPolicy
    discovery: tuple[DeskProbe, ...]
    holdout: DeskProbe | None
    discovery_reviewers: tuple[ReviewerId, ...]
    holdout_reviewers: tuple[ReviewerId, ...]
    seen_packets: tuple[Digest, ...]
    seen_excerpts: tuple[Digest, ...]

    def passes(self) -> bool:
        return (
            self.holdout is not None
            and self.holdout.passes()
            and any(
                probe.policy == self.holdout.policy and probe.passes() for probe in self.discovery
            )
        )


class DeskRelease(HashedContractModel):
    report: DeskLearningReport
    approver_id: ReviewerId
    approved_at: AwareDatetime

    @model_validator(mode="after")
    def authorized(self) -> DeskRelease:
        if not self.report.passes():
            raise ValueError("The candidate has no clean improvement on discovery and holdout.")
        if self.approver_id in (*self.report.discovery_reviewers, *self.report.holdout_reviewers):
            raise ValueError("The release approver must be independent of the case reviewers.")
        return self

    def policy(self) -> DeskPolicy:
        assert self.report.holdout is not None
        return self.report.holdout.policy


def configured_desk_policy(
    dataset_kind: Literal["archived", "synthetic", "user_provided"],
) -> tuple[DeskPolicy, Digest] | None:
    path = os.environ.get("AEGIS_DESK_POLICY_RELEASE")
    if path is None:
        return None
    from aegis.harness.desk_promotion import load_desk_policy_release

    release = load_desk_policy_release(Path(path), dataset_kind=dataset_kind)
    return release.policy(), release.content_hash


def _reviewed_answer(receipt: DeskReceipt) -> DeskAnswer:
    return (
        receipt.policy_application.reviewed_proposal
        if receipt.policy_application is not None
        else receipt.answer
    )


def _matches(observation: DeskObservation, policy: DeskPolicy) -> bool:
    if observation.receipt.status == "failed":
        return False
    answer = apply_desk_policy(observation.packet, _reviewed_answer(observation.receipt), policy)
    if answer.status != observation.reference.status:
        return False
    actual = {
        finding.text: {cite.source_id for cite in finding.citations} for finding in answer.findings
    }
    expected = {
        finding.text: {cite.source_id for cite in finding.citations}
        for finding in observation.reference.findings
    }
    return actual.keys() == expected.keys() and all(
        expected[text] <= actual[text] for text in expected
    )


def _probe(
    observations: Sequence[DeskObservation], baseline: DeskPolicy, policy: DeskPolicy
) -> DeskProbe:
    return DeskProbe(
        policy=policy,
        trials=tuple(
            DeskTrial(
                observation_hash=observation.content_hash,
                baseline_passed=_matches(observation, baseline),
                candidate_passed=_matches(observation, policy),
            )
            for observation in observations
        ),
    )


def _fingerprints(
    observations: Sequence[DeskObservation],
) -> tuple[set[Digest], set[Digest], set[ReviewerId]]:
    packets = {row.receipt.packet_hash for row in observations}
    excerpts = {item.content_hash for row in observations for item in row.packet.eligible()}
    reviewers = {row.reviewer_id for row in observations}
    if (
        len(packets) != len(observations)
        or len({row.reference.status for row in observations}) != 2
    ):
        raise ValueError("Each split needs unique packets and both answered and abstained labels.")
    return packets, excerpts, reviewers


def learn_desk_policy(
    discovery: Sequence[DeskObservation],
    holdout: Sequence[DeskObservation],
    *,
    parent: DeskRelease | ArchivedDeskRelease | None = None,
) -> DeskLearningReport:
    """Replay bounded policy edits offline. Select a composition before scoring holdout."""
    if parent is None:
        return _learn_desk_policy(discovery, holdout, parent=None, parent_hash=None)
    if isinstance(parent, DeskRelease):
        if parent.report.dataset_kind == "archived":
            raise ValueError("An archived parent requires a replayable release with observations.")
        return _learn_desk_policy(
            discovery, holdout, parent=parent, parent_hash=parent.content_hash
        )

    from aegis.harness.desk_promotion import verify_archived_desk_release

    verified = verify_archived_desk_release(parent)
    return _learn_desk_policy(
        discovery, holdout, parent=verified.approval, parent_hash=verified.content_hash
    )


def _learn_desk_policy(
    discovery: Sequence[DeskObservation],
    holdout: Sequence[DeskObservation],
    *,
    parent: DeskRelease | None,
    parent_hash: Digest | None,
) -> DeskLearningReport:
    known, known_excerpts, discovery_reviewers = _fingerprints(discovery)
    fresh, fresh_excerpts, holdout_reviewers = _fingerprints(holdout)
    if known & fresh or known_excerpts & fresh_excerpts or discovery_reviewers & holdout_reviewers:
        raise ValueError("Discovery and holdout need disjoint evidence and independent reviewers.")

    dataset_kind = discovery[0].packet.dataset_kind
    if dataset_kind == "user_provided" or any(
        row.packet.dataset_kind != dataset_kind for row in (*discovery, *holdout)
    ):
        raise ValueError("One learning cycle requires a single archived or synthetic dataset kind.")
    if parent is not None:
        if parent.report.dataset_kind != dataset_kind:
            raise ValueError("The parent release applies to a different dataset kind.")
        if fresh.intersection(parent.report.seen_packets) or fresh_excerpts.intersection(
            parent.report.seen_excerpts
        ):
            raise ValueError("The holdout overlaps case evidence from an earlier release.")
        known.update(parent.report.seen_packets)
        known_excerpts.update(parent.report.seen_excerpts)

    baseline = parent.policy() if parent is not None else DeskPolicy()
    probes: list[DeskProbe] = []
    selected: dict[str, object] = {}
    for edit in _EDITS:
        if not getattr(baseline, edit):
            candidate = baseline.model_copy(update={edit: True})
            probe = _probe(discovery, baseline, candidate)
            probes.append(probe)
            if probe.passes():
                selected[edit] = True

    if not (baseline.abstain_on_amount_conflict or selected.get("abstain_on_amount_conflict")):
        contexts: set[Digest] = set()
        for row in discovery:
            if row.reference.status == "abstained":
                contexts.update(desk_conflict_contexts(row.packet, _reviewed_answer(row.receipt)))
        active = set(baseline.conflict_contexts)
        for context in sorted(contexts - active)[: MAX_CONFLICT_CONTEXTS - len(active)]:
            revised = tuple(sorted(active | {context}))
            probe = _probe(
                discovery, baseline, baseline.model_copy(update={"conflict_contexts": revised})
            )
            probes.append(probe)
            if probe.passes():
                active.add(context)
        if active != set(baseline.conflict_contexts):
            selected["conflict_contexts"] = tuple(sorted(active))

    choice = None
    if selected:
        choice = next(probe.policy for probe in probes if probe.passes())
        composed = baseline.model_copy(update=selected)
        if composed != choice:
            composition = _probe(discovery, baseline, composed)
            if composition.passes():
                choice = composition.policy
            probes.append(composition)

    return build_hashed(
        DeskLearningReport,
        dataset_kind=dataset_kind,
        parent_release_hash=parent_hash,
        baseline=baseline,
        discovery=tuple(probes),
        holdout=_probe(holdout, baseline, choice) if choice is not None else None,
        discovery_reviewers=tuple(sorted(discovery_reviewers)),
        holdout_reviewers=tuple(sorted(holdout_reviewers)),
        seen_packets=tuple(sorted(known | fresh)),
        seen_excerpts=tuple(sorted(known_excerpts | fresh_excerpts)),
    )


def observation(
    packet: DeskPacket, receipt: DeskReceipt, reference: DeskAnswer, reviewer_id: str
) -> DeskObservation:
    return build_hashed(
        DeskObservation,
        packet=packet,
        receipt=receipt,
        reference=reference,
        reviewer_id=reviewer_id,
    )


def approve_desk_policy(
    report: DeskLearningReport, approver_id: str, approved_at: AwareDatetime
) -> DeskRelease:
    if report.dataset_kind == "archived":
        raise ValueError("Archived approval requires both sets of observations for replay.")
    return _approve_desk_policy(report, approver_id, approved_at)


def _approve_desk_policy(
    report: DeskLearningReport, approver_id: str, approved_at: AwareDatetime
) -> DeskRelease:
    return build_hashed(
        DeskRelease, report=report, approver_id=approver_id, approved_at=approved_at
    )
