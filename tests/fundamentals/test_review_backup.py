from __future__ import annotations

import json
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from aegis.fundamentals import (
    FixtureFundamentalProvider,
    load_fundamental_fixture,
    run_fundamental_graph,
)
from aegis.fundamentals.review_backup import (
    backup_review_ledger,
    restore_review_backup,
    verify_review_backup,
)
from aegis.fundamentals.thesis import ThesisLedger, ThesisLedgerError, read_thesis_reviews

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "data/fixtures/fundamentals"


def test_live_backup_and_offline_restore_preserve_legacy_and_reviewed_evidence(
    tmp_path: Path,
) -> None:
    ledger = ThesisLedger(tmp_path / "reviews.sqlite")
    prior_path, revised_path = FIXTURES / "cmpd.json", FIXTURES / "cmpd-amended.json"
    original, _, _ = load_fundamental_fixture(prior_path)
    amendment, _, _ = load_fundamental_fixture(revised_path)
    earlier = run_fundamental_graph(original, FixtureFundamentalProvider(prior_path))
    later = run_fundamental_graph(amendment, FixtureFundamentalProvider(revised_path))
    assert earlier.thesis is not None
    ledger.append(earlier.thesis)
    saved = ledger.approve(
        later,
        operation_id="review-2",
        reviewer="Analyst A",
        note="Corrected cost-of-revenue mapping after the illustrative amendment.",
    )
    snapshot = tmp_path / "offline.sqlite"
    with closing(sqlite3.connect(ledger.path)) as writer:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.execute("UPDATE thesis_approvals SET approval_json = 'uncommitted'")
        assert ledger.path.with_name(ledger.path.name + "-wal").exists()
        incomplete = tmp_path / "copied-without-wal.sqlite"
        shutil.copyfile(ledger.path, incomplete)
        with pytest.raises(ThesisLedgerError, match="backup still uses WAL"):
            verify_review_backup(incomplete)
        packed = backup_review_ledger(ledger.path, snapshot)
        writer.rollback()
    assert (packed.issuers, packed.revisions, packed.approvals, packed.legacy_revisions) == (
        1,
        2,
        1,
        1,
    )
    assert stat.S_IMODE(snapshot.stat().st_mode) == 0o600
    assert verify_review_backup(snapshot, expected_sha256=packed.sha256) == packed
    restored = tmp_path / "recovered" / "reviews.sqlite"
    cli = subprocess.run(
        [
            sys.executable,
            "-m",
            "apps.review_backup",
            "restore",
            str(snapshot),
            str(restored),
            "--sha256",
            packed.sha256,
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(cli.stdout)["sha256"] == packed.sha256
    assert restored.read_bytes() == snapshot.read_bytes()
    assert ThesisLedger(restored).history("CMPD") == (earlier.thesis, saved.thesis)
    cutoff = datetime.fromisoformat("2025-07-01T20:00:00Z")
    assert read_thesis_reviews(restored, "CMPD", cutoff) == (saved,)
    assert saved.thesis.core_claims[0].evidence_ids == ["cmpd-10ka-evidence"]
    with pytest.raises(ThesisLedgerError, match="requires a new destination"):
        restore_review_backup(snapshot, restored)
    assert read_thesis_reviews(restored, "CMPD", cutoff) == (saved,)


def test_old_schema_and_rejection_of_unsafe_or_tampered_backups(tmp_path: Path) -> None:
    source = ThesisLedger(tmp_path / "old.sqlite").path
    fixture = FIXTURES / "cmpd.json"
    request, _, _ = load_fundamental_fixture(fixture)
    thesis = run_fundamental_graph(request, FixtureFundamentalProvider(fixture)).thesis
    assert thesis is not None
    ThesisLedger(source).append(thesis)
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute("DROP TABLE thesis_approvals")
    snapshot = tmp_path / "snapshot.sqlite"
    created = backup_review_ledger(source, snapshot)
    assert created.revisions == created.legacy_revisions == 1
    assert created.approvals == 0

    destination = tmp_path / "restore.sqlite"
    sidecar = destination.with_name(destination.name + "-wal")
    sidecar.touch()
    with pytest.raises(ThesisLedgerError, match="requires a new destination"):
        restore_review_backup(snapshot, destination)
    sidecar.unlink()
    dangling = tmp_path / "not-created.sqlite"
    destination.symlink_to(dangling)
    with pytest.raises(ThesisLedgerError, match="requires a new destination"):
        restore_review_backup(snapshot, destination)
    assert destination.is_symlink() and not dangling.exists()
    destination.unlink()

    snapshot_sidecar = snapshot.with_name(snapshot.name + "-journal")
    snapshot_sidecar.touch()
    with pytest.raises(ThesisLedgerError, match="without sidecars"):
        verify_review_backup(snapshot)
    snapshot_sidecar.unlink()

    tampered = tmp_path / "tampered.sqlite"
    shutil.copyfile(snapshot, tampered)
    with closing(sqlite3.connect(tampered)) as connection, connection:
        connection.execute("UPDATE thesis_versions SET record_hash = 'invalid'")
    with pytest.raises(ThesisLedgerError, match="SHA-256 mismatch"):
        restore_review_backup(tampered, destination, expected_sha256=created.sha256)
    with pytest.raises(ThesisLedgerError, match="index or hash mismatch"):
        restore_review_backup(tampered, destination)
    assert not destination.exists()
