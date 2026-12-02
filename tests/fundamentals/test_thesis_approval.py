from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.contracts import FundamentalResearchDossier
from aegis.fundamentals.thesis import (
    ThesisApproval,
    ThesisLedger,
    ThesisLedgerError,
    compare_live_thesis_versions,
    read_thesis_reviews,
)
from apps.cli import app

FIXTURES = Path(__file__).resolve().parents[2] / "data" / "fixtures" / "fundamentals"
EARLY_CUTOFF = "2025-07-01T19:58:59+00:00"
FINAL_CUTOFF = "2025-07-01T22:00:00+02:00"


def _render_company(runner: CliRunner, output: Path, fixture: str, as_of: str) -> None:
    result = runner.invoke(
        app,
        [
            "research",
            "company",
            "CMPD",
            "--fixture",
            str(FIXTURES / fixture),
            "--as-of",
            as_of,
            "--format",
            "json",
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 0, result.output


def test_company_approval_retry_reopen_and_compare_through_cli(tmp_path: Path) -> None:
    runner = CliRunner()
    ledger_path = tmp_path / "thesis.sqlite"
    first_path, second_path = tmp_path / "original.json", tmp_path / "amendment.json"
    _render_company(runner, first_path, "cmpd.json", "2025-06-30")
    _render_company(runner, second_path, "cmpd-amended.json", "2025-07-01")
    assert not ledger_path.exists()

    def approval_args(dossier: Path, operation: str) -> list[str]:
        return [
            "research",
            "approve-thesis",
            "--ledger",
            str(ledger_path),
            "--dossier",
            str(dossier),
            "--operation-id",
            operation,
            "--reviewer",
            "Analyst A",
        ]

    first = runner.invoke(app, approval_args(first_path, "review-1"))
    assert first.exit_code == 0, first.output
    # Deliver the second save, discard the first response and retry after reopen.
    second = runner.invoke(app, approval_args(second_path, "review-2"))
    retry = runner.invoke(app, approval_args(second_path, "review-2"))
    assert second.exit_code == retry.exit_code == 0, second.output
    assert retry.output == second.output
    for path, saved in ((first_path, first), (second_path, retry)):
        dossier = FundamentalResearchDossier.model_validate_json(path.read_bytes())
        item = ThesisApproval.model_validate_json(saved.output)
        assert item.forecast == dossier.alpha_forecast
        assert item.thesis.as_of == dossier.request.as_of
        assert item.source_snapshot_hash == dossier.source_snapshot_hash

    for args in (
        approval_args(first_path, "review-2"),
        [*approval_args(second_path, "review-2"), "--note", "Changed approval content"],
    ):
        conflict = runner.invoke(app, args)
        assert conflict.exit_code == 2
        assert "already bound to another approval" in conflict.output

    history_args = ["research", "thesis-history", "CMPD", "--ledger", str(ledger_path), "--as-of"]
    early_history = runner.invoke(app, [*history_args, EARLY_CUTOFF])
    history = CliRunner().invoke(app, [*history_args, FINAL_CUTOFF])
    assert early_history.exit_code == history.exit_code == 0, history.output
    assert len(json.loads(early_history.output)) == 1
    original, amended = json.loads(history.output)
    assert [original["thesis"]["version"], amended["thesis"]["version"]] == [1, 2]
    assert amended["thesis"]["supersedes_thesis_id"] == original["thesis"]["thesis_id"]
    assert amended["reviewer"] == "Analyst A"

    snapshot_path = tmp_path / "closed-snapshot.sqlite"
    with (
        closing(sqlite3.connect(ledger_path)) as source,
        closing(sqlite3.connect(snapshot_path)) as backup,
    ):
        source.backup(backup)
    compare_args = [
        "research",
        "compare-thesis",
        "CMPD",
        "--ledger",
        str(snapshot_path),
        "--old-version",
        "1",
        "--new-version",
        "2",
        "--as-of",
    ]
    early = runner.invoke(app, [*compare_args, EARLY_CUTOFF])
    assert early.exit_code == 2
    assert "unavailable at cutoff" in early.output
    assert "cmpd-10ka-evidence" not in early.output
    comparison = runner.invoke(app, [*compare_args, FINAL_CUTOFF])
    assert comparison.exit_code == 0, comparison.output
    change = json.loads(comparison.output)
    assert change["before"]["status"] == change["after"]["status"] == "active"
    assert change["evidence_added"] == ["cmpd-10ka-evidence"]
    assert change["evidence_removed"] == ["cmpd-10k-evidence"]
    assert change["status_unchanged_with_changed_evidence"] is True


def test_concurrent_retries_and_live_wal_snapshot(tmp_path: Path) -> None:
    runner = CliRunner()
    first_path, second_path = tmp_path / "original.json", tmp_path / "amendment.json"
    _render_company(runner, first_path, "cmpd.json", "2025-06-30")
    _render_company(runner, second_path, "cmpd-amended.json", "2025-07-01")
    originals = FundamentalResearchDossier.model_validate_json(first_path.read_bytes())
    amendment = FundamentalResearchDossier.model_validate_json(second_path.read_bytes())
    ledger = ThesisLedger(tmp_path / "approvals.sqlite")
    ledger.approve(originals, operation_id="first", reviewer="analyst")

    def approve(_: int) -> ThesisApproval:
        return ThesisLedger(ledger.path).approve(
            amendment, operation_id="second", reviewer="analyst"
        )

    cutoff = datetime.fromisoformat(FINAL_CUTOFF)
    with closing(sqlite3.connect(ledger.path)) as writer:
        writer.execute("PRAGMA journal_mode = WAL")
        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(pool.map(approve, range(4)))
        assert all(receipt == receipts[0] for receipt in receipts)
        assert len(read_thesis_reviews(ledger.path, "CMPD", cutoff)) == 2
        with writer:
            writer.execute("UPDATE thesis_versions SET record_hash = 'tampered' WHERE version = 2")
            comparison = compare_live_thesis_versions(ledger.path, "CMPD", 1, 2, cutoff)
            assert comparison["after"] == receipts[0].thesis
        with pytest.raises(ThesisLedgerError, match="index or hash mismatch"):
            compare_live_thesis_versions(ledger.path, "CMPD", 1, 2, cutoff)
