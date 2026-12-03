"""Audit the offline development register against the archived evidence."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_PREFIX = "docs/factory/evidence"
_APPLE = f"{_PREFIX}/original-sec-primary/AAPL-cutoff.json"
_CATERPILLAR = f"{_PREFIX}/material-omission-audit/caterpillar-corrected-comparison.json"
_KO = f"{_PREFIX}/annual-filing-comparisons/KO-cutoff.json"
_TESLA = f"{_PREFIX}/annual-filing-comparisons/TSLA-cutoff.json"
_SOLESENCE = f"{_PREFIX}/material-omission-audit/solesence-correction.json"
_ORIGINAL_LEDGER = f"{_PREFIX}/original-sec-primary/artifact-ledger.jsonl"
_ANNUAL_LEDGER = f"{_PREFIX}/annual-filing-comparisons/annual-ledger.jsonl"
_SCOPE_DIAGNOSTIC = f"{_PREFIX}/reviewer-scope-probe/filing-map.json"
_SOURCES = (
    _APPLE,
    _CATERPILLAR,
    _KO,
    _TESLA,
    _SOLESENCE,
    _ORIGINAL_LEDGER,
    _ANNUAL_LEDGER,
    _SCOPE_DIAGNOSTIC,
)
_ACCESSION_FIELDS = ("issuer_cik", "accession", "form")
_WINDOW_FIELDS = ("issuer_cik", "accession", "period_start", "period_end")
_TESLA_AMENDMENT = "0001104659-25-042659"
_NVIDIA_ESTIMATE = "0001045810-25-000082"
_NVIDIA_REALIZED = "0001045810-25-000116"
_CAT_SCOPE = "0000018230-25-000040"
_INVENTORY_ONLY = {_TESLA_AMENDMENT, _NVIDIA_ESTIMATE, _NVIDIA_REALIZED}

# Transcribed from the two original ledgers, scope filing map and correction
# vintages. CIKs come from the issuer metadata or SEC path.
_EXPECTED_ACCESSIONS = (
    ("18230", "0000018230-24-000045", "10-Q"),
    ("18230", _CAT_SCOPE, "10-Q"),
    ("21344", "0000021344-24-000009", "10-K"),
    ("21344", "0000021344-25-000011", "10-K"),
    ("320193", "0000320193-24-000081", "10-Q"),
    ("320193", "0000320193-25-000073", "10-Q"),
    ("883107", "0001999371-25-017415", "10-Q"),
    ("883107", "0001999371-26-025094", "10-Q/A"),
    ("1045810", _NVIDIA_ESTIMATE, "8-K"),
    ("1045810", _NVIDIA_REALIZED, "10-Q"),
    ("1318605", _TESLA_AMENDMENT, "10-K/A"),
    ("1318605", "0001628280-24-002390", "10-K"),
    ("1318605", "0001628280-25-003063", "10-K"),
)

# Each entry is an explicitly supported window, including distinct duration
# and instant observations under the same accession.
_EXPECTED_WINDOWS = (
    ("18230", "0000018230-24-000045", "2024-06-30", "2024-06-30"),
    ("18230", _CAT_SCOPE, "2025-06-30", "2025-06-30"),
    ("21344", "0000021344-24-000009", "2023-01-01", "2023-12-31"),
    ("21344", "0000021344-24-000009", "2023-12-31", "2023-12-31"),
    ("21344", "0000021344-25-000011", "2024-01-01", "2024-12-31"),
    ("21344", "0000021344-25-000011", "2024-12-31", "2024-12-31"),
    ("320193", "0000320193-24-000081", "2024-03-31", "2024-06-29"),
    ("320193", "0000320193-24-000081", "2024-06-29", "2024-06-29"),
    ("320193", "0000320193-25-000073", "2025-03-30", "2025-06-28"),
    ("320193", "0000320193-25-000073", "2025-06-28", "2025-06-28"),
    ("883107", "0001999371-25-017415", "2025-07-01", "2025-09-30"),
    ("883107", "0001999371-25-017415", "2025-09-30", "2025-09-30"),
    ("883107", "0001999371-26-025094", "2025-07-01", "2025-09-30"),
    ("883107", "0001999371-26-025094", "2025-09-30", "2025-09-30"),
    ("1318605", "0001628280-24-002390", "2023-01-01", "2023-12-31"),
    ("1318605", "0001628280-24-002390", "2023-12-31", "2023-12-31"),
    ("1318605", "0001628280-25-003063", "2024-01-01", "2024-12-31"),
    ("1318605", "0001628280-25-003063", "2024-12-31", "2024-12-31"),
)


def _run(source_root: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "aegis.harness.desk_development_register",
            "--source-root",
            str(source_root),
        ],
        cwd=_ROOT,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=15,
    )


def _snapshot(source_root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(source_root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in source_root.rglob("*")
        if path.is_file()
    }


@pytest.fixture
def evidence_root(tmp_path: Path) -> Path:
    for relative in _SOURCES:
        dest = tmp_path / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_ROOT / relative, dest)
    return tmp_path


def _locate(source_root: Path, locator: dict):
    relative = locator["source_path"]
    assert relative in _SOURCES
    raw = (source_root / relative).read_bytes()
    if relative.endswith(".jsonl"):
        line = locator["line"]
        assert type(line) is int and line >= 1
        raw = raw.splitlines()[line - 1]
    pointed = json.loads(raw)
    pointer = locator["json_pointer"]
    assert not pointer or pointer.startswith("/")
    for encoded in pointer[1:].split("/") if pointer else ():
        key = encoded.replace("~1", "/").replace("~0", "~")
        pointed = pointed[int(key)] if isinstance(pointed, list) else pointed[key]
    return pointed


def _assert_supporting_window(source_root: Path, row: dict, locator: dict) -> None:
    cell = _locate(source_root, locator)
    issuer, accession, start, end = (row[key] for key in _WINDOW_FIELDS)
    url = urlsplit(cell["source_url"])
    assert url.hostname == "www.sec.gov"
    path = url.path.split("/")
    assert path[4] == issuer and path[5] == accession.replace("-", "")
    if locator["source_path"] == _APPLE:
        observation, _, provenance = cell["text"].partition(". XBRL concept ")
        assert f"Filing accession {accession}." in provenance
        assert observation.endswith(f"at {end}" if start == end else f"from {start} through {end}")
    else:
        assert cell["accession"] == accession
        assert cell["period_end"] == end
        assert (cell["period_start"] or cell["period_end"]) == start


def test_development_register_replays_only_published_windows_and_accessions(
    evidence_root: Path,
) -> None:
    before = _snapshot(evidence_root)
    local_result = _run(evidence_root)
    checkout_result = _run(_ROOT)
    assert local_result.returncode == checkout_result.returncode == 0, local_result.stderr
    assert local_result.stderr == checkout_result.stderr == b""
    assert local_result.stdout == checkout_result.stdout
    assert _snapshot(evidence_root) == before

    result = json.loads(local_result.stdout)
    assert set(result) == {"development_windows", "development_accessions"}
    windows = result["development_windows"]
    index = result["development_accessions"]
    assert set(index) == {
        "status",
        "source_sha256",
        "accessions",
        "window_provenance",
        "open_coverage",
    }
    assert index["status"] == "draft_unapproved"
    assert index["source_sha256"] == before
    assert all(set(row) == set(_WINDOW_FIELDS) for row in windows)
    assert tuple(tuple(row[key] for key in _WINDOW_FIELDS) for row in windows) == _EXPECTED_WINDOWS

    identities = index["accessions"]
    assert tuple(tuple(row[key] for key in _ACCESSION_FIELDS) for row in identities) == (
        _EXPECTED_ACCESSIONS
    )
    for identity in identities:
        located = [_locate(evidence_root, locator) for locator in identity["locators"]]
        assert located
        assert any(
            target == identity["accession"]
            or (
                isinstance(target, dict)
                and target.get("accession") == identity["accession"]
                and target.get("form", identity["form"]) == identity["form"]
            )
            for target in located
        )

    provenance = index["window_provenance"]
    assert tuple(tuple(row[key] for key in _WINDOW_FIELDS) for row in provenance) == (
        _EXPECTED_WINDOWS
    )
    for row in provenance:
        assert row["locators"]
        for locator in row["locators"]:
            _assert_supporting_window(evidence_root, row, locator)

    gaps = index["open_coverage"]
    assert all(entry["gap"].strip() for entry in gaps)
    recorded_gaps = {accession for entry in gaps for accession in entry["accessions"]}
    assert _INVENTORY_ONLY | {_CAT_SCOPE} <= recorded_gaps
    assert all(row["accession"] not in _INVENTORY_ONLY for row in windows)
    assert all(
        row["period_start"] == row["period_end"]
        for row in windows
        if row["accession"] == _CAT_SCOPE
    )


def _assert_invalid(source_root: Path) -> None:
    result = _run(source_root)
    assert result.returncode == 2
    assert result.stdout == b""
    assert len(result.stderr.strip().splitlines()) == 1
    assert b"Traceback" not in result.stderr


@pytest.mark.parametrize("missing", [_APPLE, _ANNUAL_LEDGER])
def test_missing_published_window_or_identity_source_cannot_yield_partial_output(
    evidence_root: Path, missing: str
) -> None:
    (evidence_root / missing).unlink()
    _assert_invalid(evidence_root)


@pytest.mark.parametrize("defect", ["duplicate-cik", "contradictory-form", "source-url"])
def test_inconsistent_archived_identity_cannot_yield_partial_output(
    evidence_root: Path, defect: str
) -> None:
    if defect == "source-url":
        source = evidence_root / _APPLE
        packet = json.loads(source.read_bytes())
        cell = packet["evidence"][0]
        cell["source_url"] = cell["source_url"].replace("/320193/", "/320194/", 1)
        source.write_text(json.dumps(packet), encoding="utf-8")
    else:
        source = evidence_root / _ANNUAL_LEDGER
        entries = [json.loads(line) for line in source.read_bytes().splitlines()]
        repeated = next(row for row in entries if row["accession"] == "0001628280-25-003063")
        if defect == "duplicate-cik":
            repeated["metadata"]["cik"] = "0001318606"
        else:
            repeated["form"] = "10-Q"
        source.write_text("".join(json.dumps(row) + "\n" for row in entries), encoding="utf-8")
    _assert_invalid(evidence_root)
