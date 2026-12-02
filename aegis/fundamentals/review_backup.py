"""Consistent local backups and offline verification of thesis review ledgers."""

from __future__ import annotations

import os
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from .thesis import (
    ThesisLedgerError,
    _decode_approval,
    _eligible_revisions,
    _open_read_only,
)

_SIDECARS = ("-wal", "-shm", "-journal")


@dataclass(frozen=True)
class ReviewBackupReceipt:
    sha256: str
    issuers: int
    revisions: int
    approvals: int
    legacy_revisions: int


def _source_file(path: Path) -> Path:
    path = path.resolve(strict=True)
    if not path.is_file():
        raise ThesisLedgerError("review ledger path must be a regular file")
    return path


def _sidecars(path: Path) -> tuple[Path, ...]:
    return tuple(path.with_name(path.name + suffix) for suffix in _SIDECARS)


def _assert_missing(paths: tuple[Path, ...], message: str) -> None:
    if any(path.exists() or path.is_symlink() for path in paths):
        raise ThesisLedgerError(message)


def _standalone(path: Path) -> Path:
    path = _source_file(path)
    _assert_missing(_sidecars(path), "supply a closed standalone review backup without sidecars")
    with path.open("rb") as handle:
        header = handle.read(20)
    if header[:16] != b"SQLite format 3\0":
        raise ThesisLedgerError("file is not a SQLite review backup")
    # An isolated copy of a WAL-mode main file can omit committed frames.
    if header[18:20] != b"\x01\x01":
        raise ThesisLedgerError("backup still uses WAL; export the committed ledger first")
    return path


def _destination(path: Path) -> Path:
    path = path.parent.resolve() / path.name
    _assert_missing((path, *_sidecars(path)), "backup or restore requires a new destination path")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _inspect(connection: sqlite3.Connection) -> tuple[int, int, int]:
    connection.execute("PRAGMA trusted_schema = OFF")
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ThesisLedgerError("SQLite review backup integrity check failed")
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT GLOB 'sqlite_*'"
        )
    }
    if "thesis_versions" not in tables or tables - {"thesis_versions", "thesis_approvals"}:
        raise ThesisLedgerError("file does not contain a recognized review ledger schema")
    if connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type IN ('view', 'trigger')"
    ).fetchone():
        raise ThesisLedgerError("review backup contains unexpected schema objects")
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise ThesisLedgerError("review backup has inconsistent approval relationships")
    tickers = [row[0] for row in connection.execute("SELECT DISTINCT ticker FROM thesis_versions")]
    revisions = {
        item.thesis_id: item
        for ticker in tickers
        for item in _eligible_revisions(connection, ticker, as_of=None)
    }
    if len(revisions) != connection.execute("SELECT COUNT(*) FROM thesis_versions").fetchone()[0]:
        raise ThesisLedgerError("review backup has duplicate thesis identities")
    approved_ids: set[str] = set()
    if "thesis_approvals" in tables:
        for row in connection.execute(
            "SELECT operation_id, thesis_id, request_hash, approval_json, record_hash "
            "FROM thesis_approvals"
        ):
            receipt = _decode_approval(row)
            if revisions.get(receipt.thesis.thesis_id) != receipt.thesis:
                raise ThesisLedgerError("approval does not match its thesis revision")
            if receipt.thesis.thesis_id in approved_ids:
                raise ThesisLedgerError("review backup has duplicate approvals")
            approved_ids.add(receipt.thesis.thesis_id)
    return len(tickers), len(revisions), len(approved_ids)


def verify_review_backup(
    backup: Path, *, expected_sha256: str | None = None
) -> ReviewBackupReceipt:
    """Check the closed file's SQLite structure, revision chain and approval receipts offline."""
    backup = _standalone(backup)
    with backup.open("rb") as handle:
        digest = file_digest(handle, "sha256").hexdigest()
    if expected_sha256 is not None and digest != expected_sha256.lower():
        raise ThesisLedgerError("review backup SHA-256 mismatch")
    with closing(_open_read_only(backup, immutable=True)) as connection:
        issuers, revisions, approvals = _inspect(connection)
    return ReviewBackupReceipt(digest, issuers, revisions, approvals, revisions - approvals)


def _publish(staged: Path, destination: Path) -> None:
    with staged.open("rb") as handle:
        os.fsync(handle.fileno())
    _assert_missing(_sidecars(destination), "destination contains SQLite sidecars")
    # Staging in the destination directory's filesystem allows atomic creation
    # without replacing a file that appeared after the initial path check.
    os.link(staged, destination)


def backup_review_ledger(source: Path, destination: Path) -> ReviewBackupReceipt:
    """Back up the latest committed review state even when the source uses WAL."""
    source = _source_file(source)
    destination = _destination(destination)
    with TemporaryDirectory(prefix=".review-backup-", dir=destination.parent) as directory:
        staged = Path(directory) / "reviews.sqlite"
        staged.touch(mode=0o600, exist_ok=False)
        with closing(_open_read_only(source)) as db, closing(sqlite3.connect(staged)) as copy:
            db.backup(copy)
            copy.execute("PRAGMA journal_mode = DELETE")
        receipt = verify_review_backup(staged)
        _publish(staged, destination)
    return receipt


def restore_review_backup(
    backup: Path, destination: Path, *, expected_sha256: str | None = None
) -> ReviewBackupReceipt:
    """Verify a private staged copy and publish it to the new ledger path."""
    backup = _standalone(backup)
    destination = _destination(destination)
    with TemporaryDirectory(prefix=".review-restore-", dir=destination.parent) as directory:
        staged = Path(directory) / "reviews.sqlite"
        staged.touch(mode=0o600, exist_ok=False)
        shutil.copyfile(backup, staged)
        receipt = verify_review_backup(staged, expected_sha256=expected_sha256)
        _publish(staged, destination)
    return receipt
