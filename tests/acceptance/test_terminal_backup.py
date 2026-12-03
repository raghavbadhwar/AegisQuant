from __future__ import annotations

import asyncio
import csv
import io
import json
import runpy
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx
import pytest

from aegis.contracts import canonical_json, canonical_sha256
from aegis.fundamentals import (
    FixtureFundamentalProvider,
    load_fundamental_fixture,
    run_fundamental_graph,
)
from aegis.fundamentals.thesis import ThesisApproval, ThesisLedger, read_thesis_reviews
from aegis.harness.desk_contracts import DeskPacket
from aegis.harness.desk_provider import DeskModelProvider, DeskModelResponse
from aegis.harness.model_desk import DeskReceipt, verify_desk_receipt
from apps import terminal_desk
from apps.terminal_api import create_app

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "aegis-terminal-workspace-v1"
REVIEW_NOTE = "Correct the source classification after checking the amended filing."
AFTER = "2025-08-02T00:00:00Z"
BEFORE = "2025-08-01T23:59:59Z"
DESK = "/v1/filings/desk"
FILINGS = {
    "previous": "0000000001-24-000001",
    "current": "0000000001-25-000001",
    "as_of": AFTER,
}
DESK_COMMAND = FILINGS | {
    "question": "What inventory did the company report?",
    "operation_id": "backup-completed",
}
PENDING_COMMAND = DESK_COMMAND | {"operation_id": "backup-pending"}
KEY_MARKER = "workspace-backup-test-private-placeholder"
STORES = {"reviews.sqlite", "watchlist.sqlite", "paper-runs.sqlite", "filing-desk.sqlite"}


def _cli(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "apps.terminal_backup", *(str(arg) for arg in args)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _backup(state: Path, archive: Path, destination: Path) -> subprocess.CompletedProcess[str]:
    return _cli(
        "backup",
        "--state",
        state,
        "--archive",
        archive,
        "--archive-kind",
        "synthetic",
        "--quiesced",
        destination,
    )


def _ok(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert set(receipt) == {"schema_version", "manifest_sha256", "file_count", "total_bytes"}
    assert receipt["schema_version"] == SCHEMA
    return receipt


def _reject(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert KEY_MARKER not in output
    assert REVIEW_NOTE not in output
    assert DESK_COMMAND["question"] not in output


def _json(response: httpx.Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def _capture_archive(archive: Path, *, replay: bool = False) -> None:
    examples = runpy.run_path(str(ROOT / "tests/pit_data/test_filing_review.py"))
    examples["_capture"](archive, examples["OLD"], 2024)
    examples["_capture"](archive, examples["NEW"], 2025)
    if replay:
        examples["_capture"](archive, examples["OLD"], 2024)


def _private(path: Path) -> None:
    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path


def _validate_manifest(bundle: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    raw_manifest = (bundle / "manifest.json").read_bytes()
    manifest = json.loads(raw_manifest)
    assert raw_manifest == (canonical_json(manifest) + "\n").encode()
    assert set(manifest) == {"schema_version", "archive_kind", "absent", "files"}
    assert manifest["archive_kind"] == "synthetic"
    assert manifest["schema_version"] == SCHEMA
    assert receipt["manifest_sha256"] == sha256(raw_manifest).hexdigest()
    names = [entry["path"] for entry in manifest["files"]]
    assert names == sorted(set(names))
    assert manifest["absent"] == sorted(set(manifest["absent"]))
    assert set(names) == {
        path.relative_to(bundle).as_posix()
        for path in bundle.rglob("*")
        if path.is_file() and path != bundle / "manifest.json"
    }
    assert receipt["file_count"] == len(names)
    assert receipt["total_bytes"] == sum(entry["size"] for entry in manifest["files"])
    for entry in manifest["files"]:
        content = (bundle / entry["path"]).read_bytes()
        assert entry["size"] == len(content)
        assert entry["sha256"] == sha256(content).hexdigest()
    for path in (bundle, *bundle.rglob("*")):
        _private(path)
    return manifest


class _Model:
    calls = 0

    def complete(self, *, system: str, user: str, max_tokens: int) -> DeskModelResponse:
        assert system and max_tokens
        self.calls += 1
        payload = json.loads(user)
        if "candidate" in payload:
            output = {
                "accepted": True,
                "reason": "The supplied inventory cell supports the answer.",
            }
        else:
            cell = next(item for item in payload["evidence"] if "InventoryNet" in item["text"])
            quote = cell["text"].split(". ", maxsplit=1)[0] + "."
            output = {
                "status": "answered",
                "findings": [
                    {
                        "text": quote,
                        "citations": [{"source_id": cell["source_id"], "quote": quote}],
                    }
                ],
            }
        return DeskModelResponse(
            content=json.dumps(output),
            provider="local",
            requested_model="backup-fixture",
            actual_model="backup-fixture",
            prompt_tokens=40,
            completion_tokens=10,
            total_tokens=50,
        )


def _client(state: Path, archive: Path, *, propagate: bool = True) -> httpx.AsyncClient:
    app = create_app(state, archive=archive, desk_archive_kind="synthetic")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=propagate)
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


def test_quiesced_workspace_restores_all_four_stores_and_preserves_operation_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, archive = tmp_path / "live-state", tmp_path / "live-pit"
    _capture_archive(archive, replay=True)
    raw_payload = {
        path.relative_to(archive).as_posix(): path.read_bytes()
        for path in (archive / "raw").rglob("*")
        if path.is_file()
    }
    ledger = (archive / "normalized" / "artifact_ledger.jsonl").read_bytes()
    (archive / "raw" / "unindexed.json").write_text(KEY_MARKER)
    model = _Model()
    monkeypatch.delenv("AEGIS_DESK_POLICY_RELEASE", raising=False)
    monkeypatch.setattr(DeskModelProvider, "from_env", lambda: model)

    async def seed() -> tuple[list[Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
        async with _client(state, archive, propagate=False) as client:
            assert _json(await client.put("/v1/watchlist/CMPD")) == ["CMPD"]
            approvals = [
                _json(
                    await client.post(
                        "/v1/approvals",
                        json={
                            "vintage": vintage,
                            "operation_id": f"review-{vintage}",
                            "reviewer": "Acceptance reviewer",
                            "note": note,
                        },
                    ),
                    201,
                )
                for vintage, note in [("cmpd", ""), ("cmpd-amended", REVIEW_NOTE)]
            ]
            assert approvals[1]["thesis"]["version"] == 2
            saved = _json(
                await client.post(
                    "/v1/workspace/runs",
                    json={
                        "prompt": "Backtest AAPL, MSFT from 2024-01-01 to 2024-01-12 weekly",
                        "operation_id": "saved-paper-run",
                    },
                ),
                201,
            )
            run_id = saved["summary"]["run_id"]
            paper = _json(await client.get(f"/v1/workspace/runs/{run_id}/receipt.json"))
            desk = _json(await client.post(DESK, json=DESK_COMMAND), 201)
            assert desk["status"] == "reviewed" and model.calls == 2
            packet = _json(await client.get(f"{DESK}/{desk['receipt_hash']}/packet"))
            interrupted = False

            def stop_after_reservation(_packet: DeskPacket) -> DeskReceipt:
                nonlocal interrupted
                interrupted = True
                raise RuntimeError("Simulated interruption after reservation")

            with monkeypatch.context() as interruption:
                interruption.setattr(terminal_desk, "run_configured_desk", stop_after_reservation)
                assert (await client.post(DESK, json=PENDING_COMMAND)).status_code == 500
            assert interrupted
            return approvals, paper, desk, packet

    approvals, paper, desk, packet = asyncio.run(seed())
    with closing(sqlite3.connect(state / "reviews.sqlite")) as connection:
        (corrected_hash,) = connection.execute(
            "SELECT record_hash FROM thesis_approvals WHERE operation_id = ?",
            ("review-cmpd-amended",),
        ).fetchone()
    with closing(sqlite3.connect(state / "filing-desk.sqlite")) as connection:
        operations = connection.execute(
            "SELECT operation_id, command_hash, receipt_hash "
            "FROM filing_desk_operations ORDER BY operation_id"
        ).fetchall()
    assert [row[2] for row in operations] == [desk["receipt_hash"], None]
    (state / ".env").write_text(KEY_MARKER)

    bundle, restored = tmp_path / "bundle", tmp_path / "restored"
    receipt = _ok(_backup(state, archive, bundle))
    manifest = _validate_manifest(bundle, receipt)
    assert not manifest["absent"]
    assert {path.name for path in (bundle / "state").iterdir()} == STORES
    assert (bundle / "archive/normalized/artifact_ledger.jsonl").read_bytes() == ledger
    assert sum(".filing-" in name for name in raw_payload) == 3
    assert {
        p.relative_to(bundle / "archive").as_posix(): p.read_bytes()
        for p in (bundle / "archive/raw").rglob("*")
        if p.is_file()
    } == raw_payload
    assert _ok(_cli("verify", bundle, "--sha256", receipt["manifest_sha256"])) == receipt

    state.rename(tmp_path / "original-state-moved")
    archive.rename(tmp_path / "original-archive-moved")
    assert not state.exists() and not archive.exists()
    assert _ok(_cli("restore", bundle, restored, "--sha256", receipt["manifest_sha256"])) == receipt
    for file in manifest["files"]:
        assert (restored / file["path"]).read_bytes() == (bundle / file["path"]).read_bytes()

    def forbidden_provider() -> None:
        pytest.fail("Reopening or retrying a completed or pending operation called a provider")

    monkeypatch.setattr(DeskModelProvider, "from_env", forbidden_provider)

    async def reopen() -> None:
        async with _client(restored / "state", restored / "archive") as client:
            assert _json(await client.get("/v1/watchlist")) == ["CMPD"]
            reviews = _json(await client.get("/v1/reviews/CMPD", params={"as_of": AFTER}))
            assert reviews == approvals
            assert corrected_hash == canonical_sha256(
                ThesisApproval.model_validate_json(json.dumps(reviews[1]))
            )
            before = _json(
                await client.get("/v1/filings/comparison", params=FILINGS | {"as_of": BEFORE})
            )["comparison"]
            assert {row["reason"] for row in before["changes"]} == {"input_after_cutoff"}
            assert before["source_cells"] == []
            export = await client.get("/v1/filings/comparison.csv", params=FILINGS)
            assert export.status_code == 200
            metrics = {row["metric"]: row for row in csv.DictReader(io.StringIO(export.text))}
            inventory = metrics["inventory_balance"]
            assert Decimal(inventory["change"]) == Decimal("20000")
            assert inventory["sources"].split() == [
                "https://www.sec.gov/Archives/edgar/data/1/000000000124000001/"
                "demo-2024.htm#inventory",
                "https://www.sec.gov/Archives/edgar/data/1/000000000125000001/"
                "demo-2025.htm#inventory",
            ]
            run_id = paper["summary"]["run_id"]
            reopened_paper = _json(await client.get(f"/v1/workspace/runs/{run_id}/receipt.json"))
            assert reopened_paper == paper
            assert reopened_paper["summary"]["result_digest"] == paper["summary"]["result_digest"]
            saved_desk_path = f"{DESK}/{desk['receipt_hash']}"
            restored_desk = _json(await client.get(saved_desk_path))
            restored_packet = _json(await client.get(f"{saved_desk_path}/packet"))
            assert restored_desk == desk and restored_packet == packet
            assert restored_desk["dataset_kind"] == restored_packet["dataset_kind"] == "synthetic"
            verify_desk_receipt(
                DeskReceipt.model_validate(restored_desk),
                DeskPacket.model_validate(restored_packet),
            )
            assert _json(await client.post(DESK, json=DESK_COMMAND), 201) == desk
            pending = _json(await client.post(DESK, json=PENDING_COMMAND), 409)
            assert "no completed receipt" in pending["detail"]
            assert model.calls == 2

    asyncio.run(reopen())
    with closing(sqlite3.connect(restored / "state/filing-desk.sqlite")) as connection:
        assert (
            connection.execute(
                "SELECT operation_id, command_hash, receipt_hash "
                "FROM filing_desk_operations ORDER BY operation_id"
            ).fetchall()
            == operations
        )


def test_committed_wal_frames_survive_and_uninitialized_stores_stay_absent(tmp_path: Path) -> None:
    state, archive = tmp_path / "state", tmp_path / "archive"
    archive.mkdir()
    ledger = ThesisLedger(state / "reviews.sqlite")
    fixture = ROOT / "data/fixtures/fundamentals/cmpd.json"
    request, _, _ = load_fundamental_fixture(fixture)
    dossier = run_fundamental_graph(request, FixtureFundamentalProvider(fixture))
    bundle, restored = tmp_path / "bundle", tmp_path / "restored"

    with closing(sqlite3.connect(ledger.path)) as idle:
        assert idle.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        idle.execute("PRAGMA wal_autocheckpoint=0")
        idle.execute("BEGIN")
        assert idle.execute("SELECT COUNT(*) FROM thesis_approvals").fetchone() == (0,)
        saved = ledger.approve(
            dossier, operation_id="wal-approval", reviewer="QA", note=REVIEW_NOTE
        )
        wal_path = ledger.path.with_name("reviews.sqlite-wal")
        original = ledger.path.read_bytes(), wal_path.read_bytes()
        assert len(original[1]) > 32
        with closing(sqlite3.connect(ledger.path.as_uri() + "?immutable=1", uri=True)) as main:
            assert main.execute("SELECT COUNT(*) FROM thesis_approvals").fetchone() == (0,)
        receipt = _ok(_backup(state, archive, bundle))
        assert (ledger.path.read_bytes(), wal_path.read_bytes()) == original

    manifest = _validate_manifest(bundle, receipt)
    assert {row["path"] for row in manifest["files"]} == {"state/reviews.sqlite"}
    assert set(manifest["absent"]) == {
        "archive/normalized/artifact_ledger.jsonl",
        *(f"state/{name}" for name in STORES - {"reviews.sqlite"}),
    }
    assert (bundle / "archive").is_dir()
    assert _ok(_cli("restore", bundle, restored, "--sha256", receipt["manifest_sha256"])) == receipt
    assert set(path.name for path in (restored / "state").iterdir()) == {"reviews.sqlite"}
    assert (restored / "archive").is_dir()
    restored_db = restored / "state/reviews.sqlite"
    with closing(sqlite3.connect(restored_db.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    assert read_thesis_reviews(restored_db, "CMPD", request.as_of) == (saved,)


@pytest.fixture
def archive_bundle(tmp_path: Path) -> tuple[Path, Path, Path, dict[str, Any]]:
    state, archive, bundle = tmp_path / "state", tmp_path / "archive", tmp_path / "bundle"
    state.mkdir()
    _capture_archive(archive)
    receipt = _ok(_backup(state, archive, bundle))
    return state, archive, bundle, receipt


def test_tampered_manifest_and_body_fail_even_when_body_inventory_is_resealed(
    tmp_path: Path, archive_bundle: tuple[Path, Path, Path, dict[str, Any]]
) -> None:
    _, _, bundle, receipt = archive_bundle
    altered = tmp_path / "altered"
    shutil.copytree(bundle, altered)
    manifest_path = altered / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest_path.write_text(canonical_json(manifest) + "\n\n")
    _reject(_cli("verify", altered, "--sha256", receipt["manifest_sha256"]))

    body = next((altered / "archive/raw").rglob("*.html"))
    body.write_bytes(body.read_bytes() + KEY_MARKER.encode())
    manifest_path.write_bytes((bundle / "manifest.json").read_bytes())
    rejected = tmp_path / "tampered-restore"
    _reject(_cli("restore", altered, rejected))
    assert not rejected.exists()

    entry = next(
        item for item in manifest["files"] if item["path"] == body.relative_to(altered).as_posix()
    )
    entry.update(size=body.stat().st_size, sha256=sha256(body.read_bytes()).hexdigest())
    resealed = (canonical_json(manifest) + "\n").encode()
    manifest_path.write_bytes(resealed)
    _reject(_cli("verify", altered, "--sha256", sha256(resealed).hexdigest()))
    _reject(_cli("restore", altered, rejected, "--sha256", sha256(resealed).hexdigest()))
    assert not rejected.exists()
    assert _ok(_cli("verify", bundle, "--sha256", receipt["manifest_sha256"])) == receipt


@pytest.mark.parametrize("pattern", ["*.html", "*.filing-*.json"])
def test_backup_refuses_incomplete_referenced_archive_without_publishing(
    pattern: str, tmp_path: Path, archive_bundle: tuple[Path, Path, Path, dict[str, Any]]
) -> None:
    state, archive, bundle, receipt = archive_bundle
    next((archive / "raw").rglob(pattern)).unlink()
    destination = tmp_path / "broken-export"
    _reject(_backup(state, archive, destination))
    assert not destination.exists()
    assert _ok(_cli("verify", bundle)) == receipt


def test_unquiesced_capture_outside_link_and_existing_destinations_are_refused(
    tmp_path: Path, archive_bundle: tuple[Path, Path, Path, dict[str, Any]]
) -> None:
    state, archive, bundle, receipt = archive_bundle
    rejected = tmp_path / "rejected"
    _reject(
        _cli(
            "backup",
            "--state",
            state,
            "--archive",
            archive,
            "--archive-kind",
            "synthetic",
            rejected,
        )
    )
    assert not rejected.exists()

    selected = next((bundle / "archive/raw").rglob("*.html"))
    outside = tmp_path / "outside"
    outside.write_bytes(selected.read_bytes())
    selected.unlink()
    selected.symlink_to(outside)
    _reject(_cli("verify", bundle, "--sha256", receipt["manifest_sha256"]))
    _reject(_cli("restore", bundle, rejected))
    assert not rejected.exists() and selected.is_symlink()
    expected_bytes = outside.read_bytes()
    selected.unlink()
    selected.write_bytes(expected_bytes)
    selected.chmod(0o600)
    assert _ok(_cli("verify", bundle)) == receipt

    empty = tmp_path / "existing-empty"
    empty.mkdir()
    _reject(_cli("restore", bundle, empty))
    assert list(empty.iterdir()) == []
    empty_link = tmp_path / "existing-link"
    empty_link.symlink_to(empty, target_is_directory=True)
    _reject(_cli("restore", bundle, empty_link))
    assert empty_link.is_symlink() and list(empty.iterdir()) == []
    assert outside.read_bytes() == expected_bytes
