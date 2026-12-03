"""Local model-assisted review of verified archived filing evidence."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness.desk_contracts import DeskPacket, Digest
from aegis.harness.desk_evidence import filing_desk_packet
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


class FilingDeskCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    previous: _Accession
    current: _Accession
    as_of: AwareDatetime
    question: _Question
    operation_id: _OperationId | None = None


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
    db_path: Path, packet: DeskPacket, receipt: DeskReceipt, operation: tuple[str, str] | None
) -> None:
    verify_desk_receipt(receipt, packet)
    payload = (canonical_json(packet), canonical_json(receipt))
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT evidence_json, receipt_json FROM filing_desk_receipts WHERE receipt_hash = ?",
            (receipt.receipt_hash,),
        ).fetchone()
        if existing is None:
            connection.execute(
                "INSERT INTO filing_desk_receipts (receipt_hash, evidence_json, receipt_json) "
                "VALUES (?, ?, ?)",
                (receipt.receipt_hash, *payload),
            )
        elif existing != payload:
            raise ValueError("A stored desk receipt conflicts with its digest.")
        if operation is not None:
            changed = connection.execute(
                "UPDATE filing_desk_operations SET receipt_hash = ? "
                "WHERE operation_id = ? AND command_hash = ? AND receipt_hash IS NULL",
                (receipt.receipt_hash, *operation),
            )
            if changed.rowcount != 1:
                raise ValueError("A desk receipt does not match its reserved operation.")


def _open(db_path: Path, receipt_hash: str) -> tuple[DeskPacket, DeskReceipt] | None:
    with closing(sqlite3.connect(db_path)) as connection:
        row = connection.execute(
            "SELECT evidence_json, receipt_json FROM filing_desk_receipts WHERE receipt_hash = ?",
            (receipt_hash,),
        ).fetchone()
    if row is None:
        return None
    packet = DeskPacket.model_validate_json(row[0])
    receipt = DeskReceipt.model_validate_json(row[1])
    if receipt.receipt_hash != receipt_hash:
        raise ValueError("A stored desk receipt does not match its index.")
    verify_desk_receipt(receipt, packet)
    return packet, receipt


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

    @router.post("/v1/filings/desk", status_code=201)
    def run_filing_desk(command: FilingDeskCommand) -> DeskReceipt:
        as_of = command.as_of.astimezone(UTC)
        operation = None
        if command.operation_id is not None:
            identity = command.model_dump(exclude={"operation_id"}) | {
                "as_of": as_of,
                "dataset_kind": dataset_kind,
            }
            operation = (command.operation_id, canonical_sha256(identity))
            previous = previous_attempt(operation)
            if previous is not None:
                return previous
        try:
            packet = filing_desk_packet(
                archive,
                command.previous,
                command.current,
                as_of=as_of,
                question=command.question,
                dataset_kind=dataset_kind,
            )
        except (PITArchiveError, OSError, ValueError) as exc:
            raise HTTPException(
                422, "The archive could not supply a verified filing packet."
            ) from exc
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
            record = _open(db_path, receipt_hash)
        except (sqlite3.Error, ValueError) as exc:
            raise HTTPException(500, "Filing desk receipt failed integrity verification.") from exc
        if record is None:
            raise HTTPException(404, "Filing desk receipt is unavailable.")
        return record

    return router
