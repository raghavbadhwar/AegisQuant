"""Immutable, tamper-evident living investment-thesis ledger."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import Field

from aegis.contracts import (
    FundamentalAlphaForecast,
    FundamentalResearchDossier,
    InvestmentThesis,
    canonical_json,
    canonical_sha256,
)
from aegis.contracts._base import ContractModel

from .hashing import build_hashed


class ThesisLedgerError(RuntimeError):
    pass


class ThesisApprovalConflict(ThesisLedgerError):
    """An operation ID was already used for a different approval."""


class ThesisApproval(ContractModel):
    operation_id: str = Field(min_length=1)
    reviewer: str = Field(min_length=1)
    note: str
    dossier_id: str = Field(min_length=1)
    dossier_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    thesis: InvestmentThesis
    forecast: FundamentalAlphaForecast


_ALLOWED_STATUS_TRANSITIONS = {
    "draft": {"draft", "active", "archived"},
    "active": {"active", "strengthened", "weakened", "invalidated", "resolved", "archived"},
    "strengthened": {"active", "strengthened", "weakened", "invalidated", "resolved", "archived"},
    "weakened": {"active", "strengthened", "weakened", "invalidated", "resolved", "archived"},
    "invalidated": {"archived"},
    "resolved": {"archived"},
    "archived": set(),
}


def _validate_successor(latest: InvestmentThesis | None, thesis: InvestmentThesis) -> None:
    if latest is None:
        if thesis.version != 1 or thesis.supersedes_thesis_id is not None:
            raise ThesisLedgerError("first thesis must be version one")
        return
    if thesis.version != latest.version + 1:
        raise ThesisLedgerError("thesis version must increment exactly once")
    if thesis.supersedes_thesis_id != latest.thesis_id:
        raise ThesisLedgerError("thesis must supersede the latest version")
    if thesis.as_of <= latest.as_of:
        raise ThesisLedgerError("thesis update must advance point-in-time")
    if thesis.status not in _ALLOWED_STATUS_TRANSITIONS[latest.status]:
        raise ThesisLedgerError("illegal thesis status transition")


class ThesisLedger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS thesis_versions (
                    thesis_id TEXT PRIMARY KEY,
                    ticker TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    as_of TEXT NOT NULL,
                    thesis_json TEXT NOT NULL,
                    record_hash TEXT NOT NULL,
                    UNIQUE(ticker, version)
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS thesis_approvals (
                    operation_id TEXT PRIMARY KEY,
                    thesis_id TEXT NOT NULL UNIQUE REFERENCES thesis_versions(thesis_id),
                    request_hash TEXT NOT NULL,
                    approval_json TEXT NOT NULL,
                    record_hash TEXT NOT NULL
                )"""
            )

    def append(self, thesis: InvestmentThesis) -> None:
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT thesis_json, record_hash FROM thesis_versions WHERE thesis_id = ?",
                (thesis.thesis_id,),
            ).fetchone()
            if existing:
                if existing != (canonical_json(thesis), canonical_sha256(thesis)):
                    raise ThesisLedgerError("thesis identity conflict")
                return
            _append_revision(connection, thesis, _latest_revision(connection, thesis.ticker))

    def approve(
        self,
        dossier: FundamentalResearchDossier,
        *,
        operation_id: str,
        reviewer: str,
        note: str = "",
    ) -> ThesisApproval:
        """Record the human decision and a version of the reviewed thesis atomically."""
        operation_id, reviewer = operation_id.strip(), reviewer.strip()
        if not operation_id or not reviewer:
            raise ThesisLedgerError("approval requires a nonblank operation ID and reviewer")
        dossier = FundamentalResearchDossier.model_validate_json(canonical_json(dossier))
        candidate = _eligible_thesis(dossier)
        request_hash = _approval_request_hash(operation_id, reviewer, note, dossier.content_hash)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT operation_id, thesis_id, request_hash, approval_json, record_hash "
                "FROM thesis_approvals WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            if existing is not None:
                old_approval = _decode_approval(existing)
                saved = connection.execute(
                    "SELECT thesis_id, ticker, version, as_of, thesis_json, record_hash "
                    "FROM thesis_versions WHERE thesis_id = ?",
                    (old_approval.thesis.thesis_id,),
                ).fetchone()
                if saved is None or _decode_revision(saved) != old_approval.thesis:
                    raise ThesisLedgerError("approval does not match its thesis revision")
                if existing[2] != request_hash:
                    raise ThesisApprovalConflict(
                        "operation ID is already bound to another approval"
                    )
                return old_approval

            latest = _latest_revision(connection, candidate.ticker)
            values = {
                name: getattr(candidate, name)
                for name in InvestmentThesis.model_fields
                if name != "content_hash"
            }
            values.update(
                thesis_id=f"thesis-review-{canonical_sha256(operation_id)}",
                version=latest.version + 1 if latest is not None else 1,
                supersedes_thesis_id=latest.thesis_id if latest is not None else None,
            )
            revision = build_thesis(**values)
            approval = ThesisApproval(
                operation_id=operation_id,
                reviewer=reviewer,
                note=note,
                dossier_id=dossier.dossier_id,
                dossier_hash=dossier.content_hash,
                source_snapshot_hash=dossier.source_snapshot_hash,
                thesis=revision,
                forecast=dossier.alpha_forecast,
            )
            _append_revision(connection, revision, latest)
            connection.execute(
                "INSERT INTO thesis_approvals VALUES (?, ?, ?, ?, ?)",
                (
                    operation_id,
                    revision.thesis_id,
                    request_hash,
                    canonical_json(approval),
                    canonical_sha256(approval),
                ),
            )
            return approval

    def history(self, ticker: str, as_of: datetime | None = None) -> tuple[InvestmentThesis, ...]:
        with closing(sqlite3.connect(self.path)) as connection:
            return tuple(_eligible_revisions(connection, ticker, as_of))

    def latest(self, ticker: str, as_of: datetime | None = None) -> InvestmentThesis | None:
        history = self.history(ticker, as_of)
        return history[-1] if history else None


def _eligible_thesis(dossier: FundamentalResearchDossier) -> InvestmentThesis:
    thesis, evidence, forecast = dossier.thesis, dossier.input_evidence, dossier.alpha_forecast
    if dossier.release_status != "committee_verified" or dossier.abstained or thesis is None:
        raise ThesisLedgerError("approval requires a verified, complete research dossier")
    expected = (dossier.request.ticker, dossier.request.as_of, dossier.request.horizon_days)
    if (thesis.ticker, thesis.as_of, thesis.horizon_days) != expected or (
        forecast.ticker,
        forecast.as_of,
        forecast.horizon_days,
    ) != expected:
        raise ThesisLedgerError("dossier, thesis and forecast must share a ticker and cutoff")
    if evidence is None or evidence.as_of > thesis.as_of:
        raise ThesisLedgerError("dossier evidence is unavailable at the thesis cutoff")
    linked_sources = (
        set(forecast.evidence_ids)
        | {source for claim in thesis.core_claims for source in claim.evidence_ids}
        | {source for point in thesis.checkpoints for source in point.evidence_ids}
    )
    if not linked_sources.issubset(record.evidence_id for record in evidence.records):
        raise ThesisLedgerError("thesis or forecast references evidence outside the dossier")
    return thesis


def _approval_request_hash(operation_id: str, reviewer: str, note: str, dossier_hash: str) -> str:
    return canonical_sha256((operation_id, reviewer, note, dossier_hash))


def _decode_approval(row: tuple[str, str, str, str, str]) -> ThesisApproval:
    operation_id, thesis_id, request_hash, payload, expected = row
    try:
        item = ThesisApproval.model_validate_json(payload)
    except ValueError as exc:
        raise ThesisLedgerError("invalid approval record") from exc
    if (operation_id, thesis_id, request_hash, expected) != (
        item.operation_id,
        item.thesis.thesis_id,
        _approval_request_hash(item.operation_id, item.reviewer, item.note, item.dossier_hash),
        canonical_sha256(item),
    ):
        raise ThesisLedgerError("approval ledger index or hash mismatch")
    return item


def _decode_revision(row: tuple[str, str, int, str, str, str]) -> InvestmentThesis:
    key, ticker, version, instant, payload, expected = row
    try:
        item = InvestmentThesis.model_validate_json(payload)
    except ValueError as exc:
        raise ThesisLedgerError("invalid thesis record in requested history") from exc
    if (key, ticker, version, instant, expected) != (
        item.thesis_id,
        item.ticker,
        item.version,
        item.as_of.isoformat(),
        canonical_sha256(item),
    ):
        raise ThesisLedgerError("thesis ledger index or hash mismatch")
    return item


def _latest_revision(connection: sqlite3.Connection, ticker: str) -> InvestmentThesis | None:
    row = connection.execute(
        "SELECT thesis_id, ticker, version, as_of, thesis_json, record_hash FROM thesis_versions "
        "WHERE ticker = ? ORDER BY version DESC LIMIT 1",
        (ticker,),
    ).fetchone()
    return _decode_revision(row) if row is not None else None


def _append_revision(
    connection: sqlite3.Connection, thesis: InvestmentThesis, latest: InvestmentThesis | None
) -> None:
    _validate_successor(latest, thesis)
    connection.execute(
        "INSERT INTO thesis_versions VALUES (?, ?, ?, ?, ?, ?)",
        (
            thesis.thesis_id,
            thesis.ticker,
            thesis.version,
            thesis.as_of.isoformat(),
            canonical_json(thesis),
            canonical_sha256(thesis),
        ),
    )


def build_thesis(**values: Any) -> InvestmentThesis:
    values.setdefault("contract_version", "3.0.0")
    return build_hashed(InvestmentThesis, **values)


def _eligible_revisions(
    connection: sqlite3.Connection,
    ticker: str,
    as_of: datetime | None,
    through_version: int | None = None,
) -> Iterator[InvestmentThesis]:
    if as_of is not None and as_of.utcoffset() is None:
        raise ThesisLedgerError("as-of cutoff requires a timezone offset")
    query = (
        "SELECT thesis_id, ticker, version, as_of, thesis_json, record_hash FROM thesis_versions "
        "WHERE ticker = ?"
    )
    args: tuple[str] | tuple[str, int] = (ticker,)
    if through_version is not None:
        query += " AND version <= ?"
        args = (ticker, through_version)
    latest = None
    for row in connection.execute(f"{query} ORDER BY version", args):
        item = _decode_revision(row)
        _validate_successor(latest, item)
        if as_of is not None and item.as_of > as_of:
            break
        latest = item
        yield item


def _open_read_only(path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    mode = "mode=ro&immutable=1" if immutable else "mode=ro"
    return sqlite3.connect(f"{path.resolve(strict=True).as_uri()}?{mode}", uri=True)


def read_thesis_reviews(path: Path, ticker: str, as_of: datetime) -> tuple[ThesisApproval, ...]:
    """Read approved research eligible at the cutoff from an authorized ledger path."""
    with closing(_open_read_only(path)) as connection, connection:
        connection.execute("BEGIN")
        revisions = {
            item.thesis_id: item for item in _eligible_revisions(connection, ticker, as_of)
        }
        if (
            connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'thesis_approvals'"
            ).fetchone()
            is None
        ):
            return ()
        approved = []
        for row in connection.execute(
            "SELECT a.operation_id, a.thesis_id, a.request_hash, a.approval_json, a.record_hash "
            "FROM thesis_approvals AS a JOIN thesis_versions AS v ON a.thesis_id = v.thesis_id "
            "WHERE v.ticker = ? ORDER BY v.version",
            (ticker,),
        ):
            if row[1] not in revisions:
                break
            item = _decode_approval(row)
            if item.thesis != revisions[row[1]]:
                raise ThesisLedgerError("approval does not match its thesis revision")
            approved.append(item)
    return tuple(approved)


def compare_thesis_versions(
    path: Path, ticker: str, old_version: int, new_version: int, as_of: datetime
) -> dict[str, Any]:
    """Compare a verified prefix of a closed, standalone thesis ledger snapshot."""
    path = path.resolve(strict=True)
    # Immutable mode never creates sidecars. A standalone backup is required
    # because immutable SQLite connections deliberately ignore live WAL writes.
    if any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ThesisLedgerError("supply a closed standalone SQLite backup without sidecars")
    with closing(_open_read_only(path, immutable=True)) as connection:
        return _compare(connection, ticker, old_version, new_version, as_of)


def compare_live_thesis_versions(
    path: Path, ticker: str, old_version: int, new_version: int, as_of: datetime
) -> dict[str, Any]:
    """Compare a transactionally consistent read of an authorized live ledger path."""
    with closing(_open_read_only(path)) as connection, connection:
        connection.execute("BEGIN")
        return _compare(connection, ticker, old_version, new_version, as_of)


def _compare(
    connection: sqlite3.Connection, ticker: str, old_version: int, new_version: int, as_of: datetime
) -> dict[str, Any]:
    if not 1 <= old_version < new_version:
        raise ThesisLedgerError("require 1 <= old version < new version")
    old = latest = None
    for item in _eligible_revisions(connection, ticker, as_of, new_version):
        latest = item
        if item.version == old_version:
            old = item
    if old is None or latest is None or latest.version != new_version:
        raise ThesisLedgerError("requested versions unavailable at cutoff")

    def evidence_links(item: InvestmentThesis) -> set[tuple[str, str, str]]:
        return {
            ("claim", entry.claim_id, source)
            for entry in item.core_claims
            for source in entry.evidence_ids
        } | {
            ("checkpoint", point.checkpoint_id, source)
            for point in item.checkpoints
            for source in point.evidence_ids
        }

    old_links, new_links = evidence_links(old), evidence_links(latest)
    before_ids = {link[2] for link in old_links}
    after_ids = {link[2] for link in new_links}
    return {
        "ticker": ticker,
        "as_of": as_of,
        "before": old,
        "after": latest,
        "evidence_added": sorted(after_ids - before_ids),
        "evidence_removed": sorted(before_ids - after_ids),
        "evidence_unchanged": sorted(before_ids & after_ids),
        "status_unchanged_with_changed_evidence": old.status == latest.status
        and old_links != new_links,
    }
