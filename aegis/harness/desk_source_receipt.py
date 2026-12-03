"""Deterministic source-tool receipts for original-backed filing desk packets."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, field_validator

from aegis.contracts import canonical_sha256
from aegis.harness.desk_contracts import DeskPacket, Digest
from aegis.harness.desk_evidence import filing_desk_packet
from aegis.pit_data.archive import PITArchiveError, read_artifact_ledger
from aegis.pit_data.filing_review import _source
from aegis.pit_data.models import PITArtifact
from aegis.pit_data.sec_original import has_original_primary

_Accession = Annotated[str, StringConstraints(pattern=r"^[0-9]{10}-[0-9]{2}-[0-9]{6}$")]
_Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
FilingToolReceiptVersion = Literal[
    "aegis-filing-source-tool-v1", "aegis-filing-source-tool-v2", "aegis-filing-source-tool-v3"
]


class FilingToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    previous: _Accession
    current: _Accession
    as_of: AwareDatetime
    question: _Question
    dataset_kind: Literal["archived", "synthetic"]

    @field_validator("as_of")
    @classmethod
    def utc_cutoff(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @property
    def resumable_command_hash(self) -> Digest:
        return canonical_sha256(self.model_dump() | {"resumable": True})


class FilingToolSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    accession: _Accession
    artifact_id: str
    archive_record_sha256: Digest
    primary_sha256: Digest
    original_submission_sha256: Digest | None = None
    original_submission_receipt_sha256: Digest | None = None
    original_primary_receipt_sha256: Digest | None = None
    accepted_at: AwareDatetime | None
    available_at: AwareDatetime


class FilingToolReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: FilingToolReceiptVersion = "aegis-filing-source-tool-v3"
    request: FilingToolRequest
    sources: tuple[FilingToolSource, FilingToolSource]
    packet_sha256: Digest


def _capture(artifact: PITArtifact, accession: str) -> FilingToolSource:
    metadata = artifact.metadata
    return FilingToolSource(
        accession=accession,
        artifact_id=artifact.artifact_id,
        archive_record_sha256=canonical_sha256(
            artifact.model_dump(exclude={"raw_path", "parsed_path"})
            | {"raw_filename": Path(artifact.raw_path).name}
        ),
        primary_sha256=artifact.sha256,
        original_submission_sha256=metadata.get("original_submission_sha256"),
        original_submission_receipt_sha256=metadata.get("original_submission_receipt_sha256"),
        original_primary_receipt_sha256=metadata.get("original_primary_receipt_sha256"),
        accepted_at=artifact.accepted_at,
        available_at=artifact.available_at,
    )


def filing_tool_receipt(
    root: Path,
    request: FilingToolRequest,
    packet: DeskPacket,
    *,
    schema_version: FilingToolReceiptVersion = "aegis-filing-source-tool-v3",
) -> FilingToolReceipt | None:
    ledger = root / "normalized" / "artifact_ledger.jsonl"
    captures: dict[str, PITArtifact] = {}
    for artifact in read_artifact_ledger(ledger):
        accession = artifact.accession
        if (
            accession is None
            or accession not in {request.previous, request.current}
            or artifact.source != "SEC_EDGAR"
            or artifact.artifact_type != "filing"
        ):
            continue
        if accession in captures:
            raise PITArchiveError("Filing source tool received an ambiguous archived accession.")
        captures[accession] = artifact
    if not any(has_original_primary(artifact) for artifact in captures.values()):
        return None
    previous, current = captures.get(request.previous), captures.get(request.current)
    if previous is None or current is None or previous == current:
        raise PITArchiveError("Filing source tool requires two distinct archive captures.")
    if max(previous.available_at, current.available_at) <= request.as_of:
        _source(root, previous)
        _source(root, current)
    return FilingToolReceipt(
        schema_version=schema_version,
        request=request,
        sources=(
            _capture(previous, request.previous),
            _capture(current, request.current),
        ),
        packet_sha256=canonical_sha256(packet),
    )


def verify_filing_tool_receipt(
    root: Path, packet: DeskPacket, receipt: FilingToolReceipt, command_hash: Digest
) -> None:
    request = receipt.request
    if (
        request.resumable_command_hash != command_hash
        or receipt.packet_sha256 != canonical_sha256(packet)
        or (packet.question, packet.as_of, packet.dataset_kind)
        != (request.question, request.as_of, request.dataset_kind)
    ):
        raise PITArchiveError(
            "Filing source tool receipt does not match the reserved request and packet."
        )
    if filing_tool_receipt(root, request, packet, schema_version=receipt.schema_version) != receipt:
        raise PITArchiveError("Filing source tool receipt does not match the archived captures.")
    replay = filing_desk_packet(
        root,
        request.previous,
        request.current,
        as_of=request.as_of,
        question=request.question,
        dataset_kind=request.dataset_kind,
        annual_comparisons=receipt.schema_version != "aegis-filing-source-tool-v1",
        trade_note_receivables=receipt.schema_version == "aegis-filing-source-tool-v3",
    )
    if canonical_sha256(replay) != receipt.packet_sha256:
        raise PITArchiveError(
            "Filing source tool receipt does not match the offline packet replay."
        )
