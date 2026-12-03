"""Local model-assisted review of verified archived filing evidence."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness.desk_checkpoint import DeskCheckpoint, DeskCheckpointError
from aegis.harness.desk_contracts import DeskPacket, Digest
from aegis.harness.desk_evidence import filing_desk_packet
from aegis.harness.desk_source_receipt import (
    FilingToolReceipt,
    FilingToolRequest,
    filing_tool_receipt,
    verify_filing_tool_receipt,
)
from aegis.harness.model_desk import (
    DeskReceipt,
    run_configured_desk,
    verify_desk_receipt,
)
from aegis.pit_data.archive import PITArchiveError

_Accession = Annotated[str, StringConstraints(pattern=r"^[0-9]{10}-[0-9]{2}-[0-9]{6}$")]
_Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
_OperationId = Annotated[
    str, StringConstraints(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
]
_OPERATION_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_HASH_PATTERN = re.compile(r"[0-9a-f]{64}")
FILING_DESK_JOURNAL_DIRECTORY = "filing-desk-journals"
FILING_DESK_RECOVERY_DDL = """
    CREATE TABLE IF NOT EXISTS filing_desk_recovery (
        operation_id TEXT PRIMARY KEY NOT NULL REFERENCES filing_desk_operations(operation_id),
        packet_hash TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        journal_path TEXT UNIQUE NOT NULL
    )
"""
_MAX_RECOVERY_PACKET_BYTES = 256 * 1024
_RECOVERY_QUERY = f"""
    SELECT o.operation_id, o.command_hash, o.receipt_hash, r.packet_hash,
           CASE WHEN length(CAST(r.evidence_json AS BLOB)) <= {_MAX_RECOVERY_PACKET_BYTES}
                THEN r.evidence_json END,
           r.journal_path
    FROM filing_desk_operations o
    LEFT JOIN filing_desk_recovery r ON r.operation_id = o.operation_id
"""


class FilingDeskCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    previous: _Accession
    current: _Accession
    as_of: AwareDatetime
    question: _Question
    operation_id: _OperationId | None = None
    resumable: StrictBool = False

    @model_validator(mode="after")
    def require_operation(self) -> FilingDeskCommand:
        if self.resumable and self.operation_id is None:
            raise ValueError("A resumable filing review requires an operation ID.")
        return self


def _journal_path(operation_id: str) -> str:
    return f"{FILING_DESK_JOURNAL_DIRECTORY}/{canonical_sha256(operation_id)}.jsonl"


class _RecoveryEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["aegis-terminal-filing-evidence-v2"] = (
        "aegis-terminal-filing-evidence-v2"
    )
    packet: DeskPacket
    source_tool_receipt: FilingToolReceipt


class _PublishedEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["aegis-terminal-filing-publication-v2"] = (
        "aegis-terminal-filing-publication-v2"
    )
    packet: DeskPacket
    original_operations: Annotated[tuple[_OperationId, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def ordered_operations(self) -> _PublishedEvidence:
        if self.original_operations != tuple(sorted(set(self.original_operations))):
            raise ValueError("Original filing operation IDs must be unique and ordered.")
        return self


def decode_published_evidence(payload: str) -> tuple[DeskPacket, tuple[str, ...]]:
    parsed = json.loads(payload)
    if isinstance(parsed, dict) and "schema_version" in parsed:
        evidence = _PublishedEvidence.model_validate_json(payload)
        if canonical_json(evidence) != payload:
            raise ValueError("Published original filing evidence is not canonical.")
        return evidence.packet, evidence.original_operations
    return DeskPacket.model_validate_json(payload), ()


@dataclass(frozen=True)
class FilingDeskRecovery:
    operation_id: str
    command_hash: Digest
    receipt_hash: Digest | None
    packet: DeskPacket
    packet_hash: Digest
    journal_path: str
    source_tool_receipt: FilingToolReceipt | None = None

    @property
    def association(self) -> Digest:
        payload = {
            "schema": "aegis-terminal-desk-recovery-v1",
            "operation_id": self.operation_id,
            "command_hash": self.command_hash,
            "packet_hash": self.packet_hash,
            "journal_path": self.journal_path,
        }
        if self.source_tool_receipt is not None:
            payload["schema"] = "aegis-terminal-desk-recovery-v2"
            payload["source_tool_receipt_hash"] = canonical_sha256(self.source_tool_receipt)
        return canonical_sha256(payload)

    def verify_archive(self, archive: Path) -> None:
        if self.source_tool_receipt is not None:
            verify_filing_tool_receipt(
                archive, self.packet, self.source_tool_receipt, self.command_hash
            )


def _decode_recovery(
    operation_id: str,
    command_hash: str,
    receipt_hash: str | None,
    packet_hash: str,
    packet_json: str | None,
    journal_path: str,
) -> FilingDeskRecovery:
    if (
        not isinstance(operation_id, str)
        or _OPERATION_PATTERN.fullmatch(operation_id) is None
        or not isinstance(command_hash, str)
        or _HASH_PATTERN.fullmatch(command_hash) is None
        or not isinstance(packet_json, str)
        or journal_path != _journal_path(operation_id)
    ):
        raise ValueError("A filing desk recovery has an invalid operation binding.")
    parsed = json.loads(packet_json)
    source_tool_receipt = None
    payload: DeskPacket | _RecoveryEvidence
    if isinstance(parsed, dict) and "schema_version" in parsed:
        payload = _RecoveryEvidence.model_validate_json(packet_json)
        packet = payload.packet
        source_tool_receipt = payload.source_tool_receipt
    else:
        packet = DeskPacket.model_validate_json(packet_json)
        payload = packet
    if (
        packet.dataset_kind not in {"archived", "synthetic"}
        or canonical_sha256(packet) != packet_hash
        or canonical_json(payload) != packet_json
    ):
        raise ValueError("A filing desk recovery has an invalid frozen packet.")
    return FilingDeskRecovery(
        operation_id,
        command_hash,
        receipt_hash,
        packet,
        packet_hash,
        journal_path,
        source_tool_receipt,
    )


def iter_filing_desk_recoveries(
    connection: sqlite3.Connection, *, receipt_hash: Digest | None = None
) -> Iterator[FilingDeskRecovery]:
    sql = f"{_RECOVERY_QUERY} WHERE r.operation_id IS NOT NULL"
    parameters: tuple[str, ...] = ()
    if receipt_hash is not None:
        sql += " AND o.receipt_hash = ?"
        parameters = (receipt_hash,)
    for row in connection.execute(sql, parameters):
        yield _decode_recovery(*row)


def unreserved_filing_desk_journals(
    connection: sqlite3.Connection,
    *,
    receipt_hash: Digest | None = None,
    has_recovery_table: bool = True,
) -> Iterator[str]:
    sql = "SELECT o.operation_id FROM filing_desk_operations o "
    if has_recovery_table:
        sql += "LEFT JOIN filing_desk_recovery r ON r.operation_id = o.operation_id "
    sql += "WHERE o.receipt_hash IS NOT NULL"
    if has_recovery_table:
        sql += " AND r.operation_id IS NULL"
    parameters: tuple[str, ...] = ()
    if receipt_hash is not None:
        sql += " AND o.receipt_hash = ?"
        parameters = (receipt_hash,)
    for (operation_id,) in connection.execute(sql, parameters):
        if not isinstance(operation_id, str) or not _OPERATION_PATTERN.fullmatch(operation_id):
            raise ValueError("Published filing review has an invalid operation ID.")
        yield _journal_path(operation_id)


def _journal_directory(state: Path, *, create: bool = False) -> None:
    path = state / FILING_DESK_JOURNAL_DIRECTORY
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise DeskCheckpointError("The filing desk journal directory is missing.") from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise DeskCheckpointError("Filing desk journals require a private workspace directory.")
    if create:
        fd = os.open(state, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _initialize(db_path: Path) -> None:
    db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS filing_desk_receipts (
                receipt_hash TEXT PRIMARY KEY NOT NULL,
                evidence_json TEXT NOT NULL,
                receipt_json TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS filing_desk_operations (
                operation_id TEXT PRIMARY KEY NOT NULL,
                command_hash TEXT NOT NULL,
                receipt_hash TEXT REFERENCES filing_desk_receipts(receipt_hash)
            )
        """)
        connection.execute(FILING_DESK_RECOVERY_DDL)


def _recover_operation(
    db_path: Path,
    operation: tuple[str, str],
    *,
    packet: DeskPacket | None = None,
    source_tool_receipt: FilingToolReceipt | None = None,
) -> FilingDeskRecovery | None:
    operation_id, command_hash = operation
    with closing(sqlite3.connect(db_path)) as connection, connection:
        if packet is not None:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            f"{_RECOVERY_QUERY} WHERE o.operation_id = ?", (operation_id,)
        ).fetchone()
        if row is not None:
            if row[1] != command_hash:
                raise HTTPException(409, "This operation ID belongs to a different review request.")
            if row[3] is None:
                raise HTTPException(409, "This filing review has no recoverable reservation.")
            return _decode_recovery(*row)
        if packet is None:
            return None
        payload = canonical_json(
            packet
            if source_tool_receipt is None
            else _RecoveryEvidence(packet=packet, source_tool_receipt=source_tool_receipt)
        )
        if len(payload.encode()) > _MAX_RECOVERY_PACKET_BYTES:
            raise ValueError("The frozen filing packet exceeds its recovery budget.")
        packet_hash = canonical_sha256(packet)
        rel = _journal_path(operation_id)
        record = FilingDeskRecovery(
            operation_id, command_hash, None, packet, packet_hash, rel, source_tool_receipt
        )
        _journal_directory(db_path.parent, create=True)
        DeskCheckpoint.reserve(db_path.parent / rel, packet, association=record.association)
        connection.execute(
            "INSERT INTO filing_desk_operations (operation_id, command_hash) VALUES (?, ?)",
            operation,
        )
        connection.execute(
            "INSERT INTO filing_desk_recovery VALUES (?, ?, ?, ?)",
            (operation_id, packet_hash, payload, rel),
        )
        return record


def _operation_receipt(
    db_path: Path, operation: tuple[str, str], *, reserve: bool = False
) -> str | None:
    operation_id, command_hash = operation
    with closing(sqlite3.connect(db_path)) as connection, connection:
        if reserve:
            connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT command_hash, receipt_hash FROM filing_desk_operations WHERE operation_id = ?",
            (operation_id,),
        ).fetchone()
        if row is not None:
            if row[0] != command_hash:
                raise HTTPException(409, "This operation ID belongs to a different review request.")
            if row[1] is None:
                raise HTTPException(
                    409,
                    "This review was already started and has no completed receipt. "
                    "The model request will not be rerun automatically.",
                )
            return str(row[1])
        if reserve:
            connection.execute(
                "INSERT INTO filing_desk_operations (operation_id, command_hash) VALUES (?, ?)",
                operation,
            )
    return None


def _save(
    db_path: Path,
    packet: DeskPacket,
    receipt: DeskReceipt,
    operation: tuple[str, str] | None,
    *,
    original_operation: bool = False,
) -> None:
    verify_desk_receipt(receipt, packet)
    if original_operation and operation is None:
        raise ValueError("Original filing publication requires a reserved operation.")
    packet_json = canonical_json(packet)
    receipt_json = canonical_json(receipt)
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT evidence_json, receipt_json FROM filing_desk_receipts WHERE receipt_hash = ?",
            (receipt.receipt_hash,),
        ).fetchone()
        original_ids: tuple[str, ...] = ()
        if existing is not None:
            previous_packet, original_ids = decode_published_evidence(existing[0])
            if (
                canonical_json(previous_packet) != packet_json
                or existing[1] != receipt_json
                or (not original_ids and existing[0] != packet_json)
            ):
                raise ValueError("A stored desk receipt conflicts with its digest.")
        if original_operation and operation is not None:
            original_ids = tuple(sorted(set(original_ids) | {operation[0]}))
        published = (
            canonical_json(_PublishedEvidence(packet=packet, original_operations=original_ids))
            if original_ids
            else packet_json
        )
        if existing is None:
            connection.execute(
                "INSERT INTO filing_desk_receipts (receipt_hash, evidence_json, receipt_json) "
                "VALUES (?, ?, ?)",
                (receipt.receipt_hash, published, receipt_json),
            )
        elif existing[0] != published:
            connection.execute(
                "UPDATE filing_desk_receipts SET evidence_json = ? WHERE receipt_hash = ?",
                (published, receipt.receipt_hash),
            )
        if operation is not None:
            changed = connection.execute(
                "UPDATE filing_desk_operations SET receipt_hash = ? "
                "WHERE operation_id = ? AND command_hash = ? AND receipt_hash IS NULL",
                (receipt.receipt_hash, *operation),
            )
            if changed.rowcount != 1:
                raise ValueError("A desk receipt does not match its reserved operation.")


@dataclass(frozen=True)
class _PublishedReview:
    packet: DeskPacket
    receipt: DeskReceipt
    original_operations: tuple[str, ...]
    recoveries: tuple[FilingDeskRecovery, ...]
    unreserved_journals: tuple[str, ...]


def _open(
    db_path: Path, receipt_hash: str, *, linked_recoveries: bool = False
) -> _PublishedReview | None:
    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute("BEGIN")
        row = connection.execute(
            "SELECT evidence_json, receipt_json FROM filing_desk_receipts WHERE receipt_hash = ?",
            (receipt_hash,),
        ).fetchone()
        if row is None:
            return None
        recoveries: tuple[FilingDeskRecovery, ...] = ()
        unreserved: tuple[str, ...] = ()
        if linked_recoveries:
            recoveries = tuple(iter_filing_desk_recoveries(connection, receipt_hash=receipt_hash))
            unreserved = tuple(
                unreserved_filing_desk_journals(connection, receipt_hash=receipt_hash)
            )
    packet, original_ids = decode_published_evidence(row[0])
    receipt = DeskReceipt.model_validate_json(row[1])
    if receipt.receipt_hash != receipt_hash:
        raise ValueError("A stored desk receipt does not match its index.")
    verify_desk_receipt(receipt, packet)
    if linked_recoveries:
        original_links = tuple(
            sorted(item.operation_id for item in recoveries if item.source_tool_receipt is not None)
        )
        if original_links != original_ids:
            raise ValueError("Published filing source operations do not match their index.")
    return _PublishedReview(packet, receipt, original_ids, recoveries, unreserved)


def create_desk_router(
    state: Path,
    archive: Path,
    *,
    dataset_kind: Literal["archived", "synthetic"] = "archived",
) -> APIRouter:
    """Mount the filing desk under the terminal's local host and origin controls."""
    db_path = state / "filing-desk.sqlite"
    _initialize(db_path)
    router = APIRouter()

    def previous_attempt(
        operation: tuple[str, str], *, reserve: bool = False
    ) -> DeskReceipt | None:
        try:
            receipt_hash = _operation_receipt(db_path, operation, reserve=reserve)
        except sqlite3.Error as exc:
            raise HTTPException(500, "The filing desk could not access the operation.") from exc
        return open_filing_desk(receipt_hash) if receipt_hash is not None else None

    def archive_packet(command: FilingDeskCommand) -> DeskPacket:
        try:
            return filing_desk_packet(
                archive,
                command.previous,
                command.current,
                as_of=command.as_of.astimezone(UTC),
                question=command.question,
                dataset_kind=dataset_kind,
            )
        except (PITArchiveError, OSError, ValueError) as exc:
            raise HTTPException(
                422, "The archive could not supply a verified filing packet."
            ) from exc

    def resume_filing_desk(command: FilingDeskCommand, operation: tuple[str, str]) -> DeskReceipt:
        try:
            recovery = _recover_operation(db_path, operation)
            if recovery is None:
                packet = archive_packet(command)
                source_request = FilingToolRequest(
                    previous=command.previous,
                    current=command.current,
                    as_of=command.as_of,
                    question=command.question,
                    dataset_kind=dataset_kind,
                )
                source = filing_tool_receipt(archive, source_request, packet)
                recovery = _recover_operation(
                    db_path, operation, packet=packet, source_tool_receipt=source
                )
            if recovery is None or recovery.packet.dataset_kind != dataset_kind:
                raise ValueError("Filing desk recovery is not bound to this workspace.")
            recovery.verify_archive(archive)
            _journal_directory(state)
            with DeskCheckpoint.open(
                state / recovery.journal_path, recovery.packet, association=recovery.association
            ) as checkpoint:
                # Another request can finalize between lookup and lock acquisition.
                latest = _recover_operation(db_path, operation)
                if latest is None or latest.association != recovery.association:
                    raise ValueError("Filing desk reservation changed unexpectedly.")
                receipt = checkpoint.final_receipt
                original_operation = recovery.source_tool_receipt is not None
                if latest.receipt_hash is not None:
                    published = _open(db_path, latest.receipt_hash)
                    if (
                        receipt is None
                        or published is None
                        or (published.packet, published.receipt) != (recovery.packet, receipt)
                        or (recovery.operation_id in published.original_operations)
                        != original_operation
                    ):
                        raise ValueError("Filing desk journal is missing its published receipt.")
                    return receipt
                if receipt is None:
                    receipt = checkpoint.finish(
                        run_configured_desk(recovery.packet, checkpoint=checkpoint)
                    )
                _save(
                    db_path,
                    recovery.packet,
                    receipt,
                    operation,
                    original_operation=original_operation,
                )
                return receipt
        except DeskCheckpointError as exc:
            raise HTTPException(
                409, "The filing desk cannot safely resume this operation."
            ) from exc
        except (sqlite3.Error, OSError, ValueError, PITArchiveError) as exc:
            raise HTTPException(
                500, "The filing desk could not recover a verified review."
            ) from exc

    @router.post("/v1/filings/desk", status_code=201)
    def run_filing_desk(command: FilingDeskCommand) -> DeskReceipt:
        operation = None
        if command.operation_id is not None:
            identity = command.model_dump(exclude={"operation_id", "resumable"}) | {
                "as_of": command.as_of.astimezone(UTC),
                "dataset_kind": dataset_kind,
            }
            if command.resumable:
                identity["resumable"] = True
            operation = (command.operation_id, canonical_sha256(identity))
            if command.resumable:
                return resume_filing_desk(command, operation)
            previous = previous_attempt(operation)
            if previous is not None:
                return previous
        packet = archive_packet(command)
        if operation is not None:
            previous = previous_attempt(operation, reserve=True)
            if previous is not None:
                return previous
        receipt = run_configured_desk(packet)
        try:
            _save(db_path, packet, receipt, operation)
        except (sqlite3.Error, ValueError) as exc:
            raise HTTPException(500, "The filing desk could not save a verified receipt.") from exc
        return receipt

    @router.get("/v1/filings/desk/{receipt_hash}")
    def open_filing_desk(receipt_hash: Digest) -> DeskReceipt:
        return open_review(receipt_hash)[1]

    @router.get("/v1/filings/desk/{receipt_hash}/packet")
    def open_filing_desk_packet(receipt_hash: Digest) -> DeskPacket:
        return open_review(receipt_hash)[0]

    def open_review(receipt_hash: Digest) -> tuple[DeskPacket, DeskReceipt]:
        try:
            record = _open(db_path, receipt_hash, linked_recoveries=True)
            if record is None:
                raise HTTPException(404, "Filing desk receipt is unavailable.")
            for journal in record.unreserved_journals:
                try:
                    (state / journal).lstat()
                except FileNotFoundError:
                    continue
                raise ValueError("Published filing review has an unindexed journal.")
            for recovery in record.recoveries:
                if (
                    recovery.packet_hash != canonical_sha256(record.packet)
                    or recovery.packet.dataset_kind != dataset_kind
                ):
                    raise ValueError("Published filing review does not match its reservation.")
                recovery.verify_archive(archive)
                _journal_directory(state)
                final = DeskCheckpoint.inspect(
                    state / recovery.journal_path, recovery.packet, association=recovery.association
                )
                if final != record.receipt:
                    raise ValueError("Published filing review does not match its journal.")
        except (sqlite3.Error, OSError, ValueError, PITArchiveError, DeskCheckpointError) as exc:
            raise HTTPException(500, "Filing desk receipt failed integrity verification.") from exc
        return record.packet, record.receipt

    return router
