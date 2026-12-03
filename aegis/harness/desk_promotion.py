"""Verify and publish bounded, offline-replayable archived policy releases."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, TypeAdapter, model_validator

from aegis.contracts import canonical_json, canonical_sha256
from aegis.contracts.quant import FrozenContractModel, HashedContractModel
from aegis.harness.desk_contracts import Digest
from aegis.harness.desk_learning import (
    DeskLearningReport,
    DeskObservation,
    DeskRelease,
    _approve_desk_policy,
    _learn_desk_policy,
)
from aegis.harness.desk_policy import DeskPolicy

MAX_ARCHIVED_RELEASE_BYTES = 4 * 1024 * 1024
MAX_ARCHIVED_GENERATIONS = 8
MAX_ARCHIVED_SPLIT_OBSERVATIONS = 32
_SCHEMA: Literal["aegis-archived-desk-release-v1"] = "aegis-archived-desk-release-v1"

ObservationSplit = Annotated[
    tuple[DeskObservation, ...], Field(min_length=1, max_length=MAX_ARCHIVED_SPLIT_OBSERVATIONS)
]


class ArchivedDeskGeneration(FrozenContractModel):
    release: DeskRelease
    discovery: ObservationSplit
    holdout: ObservationSplit


class ArchivedDeskRelease(HashedContractModel):
    schema_version: Literal["aegis-archived-desk-release-v1"] = _SCHEMA
    lineage: Annotated[
        tuple[ArchivedDeskGeneration, ...], Field(min_length=1, max_length=MAX_ARCHIVED_GENERATIONS)
    ]

    @property
    def approval(self) -> DeskRelease:
        return self.lineage[-1].release

    @property
    def report(self) -> DeskLearningReport:
        return self.approval.report

    def policy(self) -> DeskPolicy:
        return self.approval.policy()

    @model_validator(mode="after")
    def replay_lineage(self) -> ArchivedDeskRelease:
        _check_artifact_size(canonical_json(self).encode())
        parent = None
        for index, generation in enumerate(self.lineage):
            parent_hash = _lineage_hash(self.lineage[:index]) if index else None
            approved = generation.release
            if approved.report.dataset_kind != "archived":
                raise ValueError("Archived lineage requires archived reports and observations.")
            if approved.report.parent_release_hash != parent_hash:
                raise ValueError("Archived lineage does not bind its immediate parent release.")
            replayed = _learn_desk_policy(
                generation.discovery, generation.holdout, parent=parent, parent_hash=parent_hash
            )
            if replayed != approved.report:
                raise ValueError("Archived release report does not match deterministic replay.")
            parent = approved
        return self


def _lineage_hash(lineage: tuple[ArchivedDeskGeneration, ...]) -> Digest:
    return canonical_sha256({"schema_version": _SCHEMA, "lineage": lineage})


def _check_artifact_size(payload: bytes) -> None:
    # The on-disk CLI artifact ends with a newline.
    if len(payload) + 1 > MAX_ARCHIVED_RELEASE_BYTES:
        raise ValueError("Desk release proof exceeds the 4 MiB size limit.")


def read_bounded_desk_file(path: Path, *, max_bytes: int = MAX_ARCHIVED_RELEASE_BYTES) -> bytes:
    if not path.is_file():
        raise OSError("provide a regular desk JSON file")
    with path.open("rb") as source:
        payload = source.read(max_bytes + 1)
    if len(payload) > max_bytes:
        raise ValueError("Desk release or observations exceed the 4 MiB size limit.")
    return payload


def load_archived_observations(
    discovery_paths: Sequence[Path], holdout_paths: Sequence[Path]
) -> tuple[tuple[DeskObservation, ...], tuple[DeskObservation, ...]]:
    if max(len(discovery_paths), len(holdout_paths)) > MAX_ARCHIVED_SPLIT_OBSERVATIONS:
        raise ValueError("Archived approval supports at most 32 observations per split.")
    remaining = MAX_ARCHIVED_RELEASE_BYTES
    splits = []
    for paths in (discovery_paths, holdout_paths):
        observations = []
        for path in paths:
            body = read_bounded_desk_file(path, max_bytes=remaining)
            remaining -= len(body)
            observations.append(DeskObservation.model_validate_json(body))
        splits.append(tuple(observations))
    return splits[0], splits[1]


def load_desk_policy_release(
    path: Path, *, dataset_kind: Literal["archived", "synthetic", "user_provided"]
) -> DeskRelease | ArchivedDeskRelease:
    release: DeskRelease | ArchivedDeskRelease
    if dataset_kind == "synthetic":
        release = DeskRelease.model_validate_json(path.read_bytes())
    elif dataset_kind == "archived":
        adapter: TypeAdapter[DeskRelease | ArchivedDeskRelease] = TypeAdapter(
            DeskRelease | ArchivedDeskRelease
        )
        release = adapter.validate_json(read_bounded_desk_file(path))
    else:
        raise ValueError("The selected policy release applies to a different dataset kind.")
    if release.report.dataset_kind != dataset_kind:
        raise ValueError("The selected policy release applies to a different dataset kind.")
    if isinstance(release, DeskRelease) and release.report.dataset_kind == "archived":
        raise ValueError("Legacy archived releases need original observations and replay approval.")
    return release


def verify_archived_desk_release(release: ArchivedDeskRelease) -> ArchivedDeskRelease:
    # Revalidate in-memory instances too, including copied nested receipt records.
    body = canonical_json(release).encode()
    _check_artifact_size(body)
    return ArchivedDeskRelease.model_validate_json(body)


def approve_archived_desk_policy(
    report: DeskLearningReport,
    approver_id: str,
    approved_at: AwareDatetime,
    *,
    discovery: Sequence[DeskObservation],
    holdout: Sequence[DeskObservation],
    parent: ArchivedDeskRelease | None = None,
) -> ArchivedDeskRelease:
    if report.dataset_kind != "archived":
        raise ValueError("Replay approval applies to archived reports.")
    if parent is not None and not isinstance(parent, ArchivedDeskRelease):
        raise ValueError("Archived approval requires a replayable parent release.")
    if report.parent_release_hash != (parent.content_hash if parent is not None else None):
        raise ValueError("Archived approval requires the report's exact parent release.")
    lineage = parent.lineage if parent is not None else ()
    if len(lineage) >= MAX_ARCHIVED_GENERATIONS:
        raise ValueError("Archived releases support at most eight generations.")
    sealed = _approve_desk_policy(report, approver_id, approved_at)
    generation = ArchivedDeskGeneration(
        release=sealed, discovery=tuple(discovery), holdout=tuple(holdout)
    )
    lineage = (*lineage, generation)
    payload = canonical_json(
        {"schema_version": _SCHEMA, "lineage": lineage, "content_hash": _lineage_hash(lineage)}
    ).encode()
    _check_artifact_size(payload)
    return ArchivedDeskRelease.model_validate_json(payload)
