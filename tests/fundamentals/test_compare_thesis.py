import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from click.testing import Result
from typer.testing import CliRunner

from aegis.contracts import ThesisCheckpoint, ThesisClaim
from aegis.fundamentals.thesis import ThesisLedger, build_thesis
from apps.cli import app


def _snapshot(path: Path) -> None:
    ledger = ThesisLedger(path)
    for version, source in enumerate(("prior-filing", "latest-filing"), start=1):
        ledger.append(
            build_thesis(
                ticker="CMPD",
                thesis_id=f"cmpd-{version}",
                version=version,
                as_of=datetime(2025, 1, version, 14, tzinfo=UTC),
                horizon_days=90,
                supersedes_thesis_id="cmpd-1" if version == 2 else None,
                status="active",
                core_claims=[
                    ThesisClaim(
                        claim_id="margin",
                        statement="Margins support the case.",
                        status="active",
                        evidence_ids=[source, "restated-series"],
                    )
                ],
                risks=["Input costs"],
                invalidation_conditions=["Two quarters below threshold"],
                valuation_case_ids=["base"],
                checkpoints=[
                    ThesisCheckpoint(
                        checkpoint_id="report",
                        condition="Review the next report.",
                        status="pending",
                        due_at=datetime(2025, 4, 1, tzinfo=UTC),
                        evidence_ids=["report-calendar"],
                    )
                ],
            )
        )


def _compare(path: Path, cutoff: str) -> Result:
    return CliRunner().invoke(
        app,
        [
            "research",
            "compare-thesis",
            "CMPD",
            "--ledger",
            str(path),
            "--old-version",
            "1",
            "--new-version",
            "2",
            "--as-of",
            cutoff,
        ],
    )


def test_same_status_with_different_evidence_at_exact_cutoff(tmp_path: Path) -> None:
    path = tmp_path / "sealed.sqlite"
    _snapshot(path)
    original = path.read_bytes()
    result = _compare(path, "2025-01-02T19:30:00+05:30")
    assert result.exit_code == 0, result.output
    value = json.loads(result.output)
    assert value["before"]["status"] == value["after"]["status"] == "active"
    assert value["before"]["core_claims"][0]["statement"] == "Margins support the case."
    assert value["after"]["invalidation_conditions"] == ["Two quarters below threshold"]
    assert value["evidence_added"] == ["latest-filing"]
    assert value["evidence_removed"] == ["prior-filing"]
    assert value["evidence_unchanged"] == ["report-calendar", "restated-series"]
    assert value["status_unchanged_with_changed_evidence"] is True
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_comparison_fails_closed_without_creating_a_database(tmp_path: Path) -> None:
    path = tmp_path / "sealed.sqlite"
    cutoff = "2025-01-02T14:00:00Z"
    assert _compare(path, cutoff).exit_code == 2
    assert list(tmp_path.iterdir()) == []
    _snapshot(path)
    too_early = _compare(path, "2025-01-02T13:59:59.999999Z")
    assert too_early.exit_code == 2
    assert "cutoff" in too_early.output and "latest-filing" not in too_early.output
    sidecar = path.with_name(f"{path.name}-wal")
    sidecar.touch()
    assert "without sidecars" in _compare(path, cutoff).output
    sidecar.unlink()
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE thesis_versions SET record_hash = 'bad' WHERE version = 1")
    assert "index or hash mismatch" in _compare(path, cutoff).output
