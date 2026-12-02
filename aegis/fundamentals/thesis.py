"""Immutable, tamper-evident living investment-thesis ledger."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from aegis.contracts import InvestmentThesis, canonical_json, canonical_sha256

from .hashing import build_hashed


class ThesisLedgerError(RuntimeError):
    pass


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
        with sqlite3.connect(self.path) as connection:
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

    def append(self, thesis: InvestmentThesis) -> None:
        payload = canonical_json(thesis)
        digest = canonical_sha256(thesis)
        with sqlite3.connect(self.path) as connection:
            existing = connection.execute(
                "SELECT thesis_json, record_hash FROM thesis_versions WHERE thesis_id = ?",
                (thesis.thesis_id,),
            ).fetchone()
            if existing:
                if existing != (payload, digest):
                    raise ThesisLedgerError("thesis identity conflict")
                return
            latest_row = connection.execute(
                "SELECT thesis_json FROM thesis_versions WHERE ticker = ? "
                "ORDER BY version DESC LIMIT 1",
                (thesis.ticker,),
            ).fetchone()
            latest = InvestmentThesis.model_validate_json(latest_row[0]) if latest_row else None
            _validate_successor(latest, thesis)
            connection.execute(
                "INSERT INTO thesis_versions VALUES (?, ?, ?, ?, ?, ?)",
                (
                    thesis.thesis_id,
                    thesis.ticker,
                    thesis.version,
                    thesis.as_of.isoformat(),
                    payload,
                    digest,
                ),
            )

    def history(self, ticker: str, as_of=None) -> tuple[InvestmentThesis, ...]:  # type: ignore[no-untyped-def]
        query = "SELECT thesis_json, record_hash FROM thesis_versions WHERE ticker = ?"
        params: list[object] = [ticker]
        if as_of is not None:
            query += " AND as_of <= ?"
            params.append(as_of.isoformat())
        query += " ORDER BY version"
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute(query, params).fetchall()
        values = []
        for payload, expected in rows:
            thesis = InvestmentThesis.model_validate_json(payload)
            if canonical_sha256(thesis) != expected:
                raise ThesisLedgerError("thesis ledger tampering detected")
            values.append(thesis)
        return tuple(values)

    def latest(self, ticker: str, as_of=None) -> InvestmentThesis | None:  # type: ignore[no-untyped-def]
        history = self.history(ticker, as_of)
        return history[-1] if history else None


def build_thesis(**values: Any) -> InvestmentThesis:
    values.setdefault("contract_version", "3.0.0")
    return build_hashed(InvestmentThesis, **values)


def compare_thesis_versions(
    path: Path, ticker: str, old_version: int, new_version: int, as_of: datetime
) -> dict[str, Any]:
    """Compare a verified prefix of a closed, standalone thesis ledger snapshot."""
    if not 1 <= old_version < new_version:
        raise ThesisLedgerError("require 1 <= old version < new version")
    if as_of.utcoffset() is None:
        raise ThesisLedgerError("as-of cutoff requires a timezone offset")
    path = path.resolve(strict=True)
    # Immutable mode never creates sidecars. A standalone backup is required
    # because immutable SQLite connections deliberately ignore live WAL writes.
    if any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ThesisLedgerError("supply a closed standalone SQLite backup without sidecars")
    old = latest = None
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
        for key, version, instant, payload, expected in db.execute(
            "SELECT thesis_id, version, as_of, thesis_json, record_hash FROM thesis_versions "
            "WHERE ticker = ? AND version <= ? ORDER BY version",
            (ticker, new_version),
        ):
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
            if item.as_of > as_of:
                raise ThesisLedgerError("requested versions unavailable at cutoff")
            _validate_successor(latest, item)
            latest = item
            if version == old_version:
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
