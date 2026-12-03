"""Exercise terminal recovery through local ASGI requests and workspace bundles."""

from __future__ import annotations

import asyncio
import json
import runpy
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Event

import httpx
import pytest

from aegis.contracts import RunMode, canonical_json, canonical_sha256
from aegis.harness.desk_checkpoint import DeskCheckpoint
from aegis.harness.desk_contracts import DeskPacket
from aegis.harness.desk_evidence import filing_desk_packet
from aegis.harness.desk_provider import DeskModelProvider, DeskModelProviderError, DeskModelResponse
from aegis.harness.model_desk import DeskAttempt, DeskReceipt, verify_desk_receipt
from apps import terminal_desk
from apps.terminal_api import create_app
from apps.workspace_backup import (
    WorkspaceBackupError,
    backup_workspace,
    restore_workspace,
    verify_workspace,
)

_ROUTE = "/v1/filings/desk"
_PREVIOUS = "0000000001-24-000001"
_CURRENT = "0000000001-25-000001"
_AS_OF = datetime(2025, 8, 2, tzinfo=UTC)
_QUESTION = "What inventory did the company report?"
_COMMAND = {
    "previous": _PREVIOUS,
    "current": _CURRENT,
    "as_of": _AS_OF.isoformat(),
    "question": _QUESTION,
    "operation_id": "recoverable-review",
    "resumable": True,
}
_ANALYST = "recovery-analyst"
_REVIEWER = "recovery-reviewer"
_QUOTE = "Consolidated net inventory was 460000 USD at 2025-06-30."


class _Interrupted(RuntimeError):
    """Controlled interruption without a returned model outcome."""


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, Path]:
    state, archive = tmp_path / "state", tmp_path / "archive"
    fixture = Path(__file__).resolve().parents[1] / "pit_data" / "test_filing_review.py"
    capture = runpy.run_path(str(fixture))["_capture"]
    capture(archive, _PREVIOUS, 2024)
    capture(archive, _CURRENT, 2025)
    return state, archive


@pytest.fixture(autouse=True)
def _configure(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in (
        "AEGIS_DESK_BASE_URL",
        "AEGIS_DESK_EXPECTED_MODEL",
        "AEGIS_DESK_REVIEWER_EXPECTED_MODEL",
        "AEGIS_DESK_POLICY_RELEASE",
        "AEGIS_DESK_RESPONSE_MODE",
    ):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("AEGIS_DESK_PROVIDER", "local")
    monkeypatch.setenv("AEGIS_DESK_MODEL", _ANALYST)
    monkeypatch.setenv("AEGIS_DESK_REVIEWER_MODEL", _REVIEWER)


def _client(workspace: tuple[Path, Path]) -> httpx.AsyncClient:
    state, archive = workspace
    app = create_app(state, archive=archive, desk_archive_kind="synthetic")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


def _provider(
    monkeypatch: pytest.MonkeyPatch, *, before_reply: Callable[[str], None] | None = None
) -> list[str]:
    calls: list[str] = []

    def complete(
        self: DeskModelProvider,
        *,
        system: str,
        user: str,
        max_tokens: int = 384,
        mode: RunMode = "live_research",
    ) -> DeskModelResponse:
        assert system and max_tokens > 0 and mode == "live_research"
        calls.append(self.model_id)
        if before_reply is not None:
            before_reply(self.model_id)
        payload = json.loads(user)
        if self.model_id == _ANALYST:
            source = next(row for row in payload["evidence"] if row["text"].startswith(_QUOTE))
            output = {
                "status": "answered",
                "findings": [
                    {
                        "text": _QUOTE,
                        "citations": [{"source_id": source["source_id"], "quote": _QUOTE}],
                    },
                ],
            }
        else:
            assert self.model_id == _REVIEWER
            assert payload["candidate"]["findings"][0]["text"] == _QUOTE
            output = {"accepted": True, "reason": "The archived cell supports the finding."}
        return DeskModelResponse(
            content=canonical_json(output),
            provider=self.provider,
            requested_model=self.model_id,
            actual_model=self.expected_model,
            prompt_tokens=40,
            completion_tokens=10,
            total_tokens=50,
        )

    monkeypatch.setattr(DeskModelProvider, "complete", complete)
    return calls


def _track_journal_paths(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    original = DeskCheckpoint.open
    opened: list[Path] = []

    def tracked(path: Path, packet: DeskPacket, *args, **kwargs):
        opened.append(Path(path))
        return original(path, packet, *args, **kwargs)

    monkeypatch.setattr(DeskCheckpoint, "open", staticmethod(tracked))
    return opened


async def _interrupt_after_analyst(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> DeskAttempt:
    original = DeskCheckpoint.complete
    committed: list[DeskAttempt] = []

    def stop(checkpoint: DeskCheckpoint, attempt: DeskAttempt, reply: str | None) -> None:
        original(checkpoint, attempt, reply)
        if attempt.role == "analyst" and reply is not None:
            committed.append(attempt)
            raise _Interrupted("Fixture interruption after durable analyst completion")

    with monkeypatch.context() as local:
        local.setattr(DeskCheckpoint, "complete", stop)
        interrupted = await client.post(_ROUTE, json=_COMMAND)
    assert interrupted.status_code >= 400, interrupted.text
    assert len(committed) == 1, interrupted.text
    return committed[0]


def _backup(workspace: tuple[Path, Path], bundle: Path):
    return backup_workspace(*workspace, bundle, archive_kind="synthetic", quiesced=True)


def _round_trip(tmp_path: Path, workspace: tuple[Path, Path]) -> tuple[Path, Path]:
    bundle, restore = tmp_path / "bundle", tmp_path / "restore"
    saved = _backup(workspace, bundle)
    assert verify_workspace(bundle, expected_sha256=saved.manifest_sha256) == saved
    assert restore_workspace(bundle, restore, expected_sha256=saved.manifest_sha256) == saved
    return restore / "state", restore / "archive"


async def _verify_saved(
    client: httpx.AsyncClient, response: httpx.Response, expected_packet: DeskPacket
) -> DeskReceipt:
    assert response.status_code == 201, response.text
    receipt = DeskReceipt.model_validate_json(response.content)
    url = f"{_ROUTE}/{receipt.receipt_hash}"
    stored = await client.get(url)
    packet_reply = await client.get(f"{url}/packet")
    assert stored.status_code == packet_reply.status_code == 200
    assert stored.content == response.content
    retained = DeskPacket.model_validate_json(packet_reply.content)
    assert canonical_json(retained) == canonical_json(expected_packet)
    assert receipt.packet_hash == canonical_sha256(expected_packet)
    verify_desk_receipt(receipt, retained)
    return receipt


def _expected_packet(archive: Path) -> DeskPacket:
    return filing_desk_packet(
        archive, _PREVIOUS, _CURRENT, as_of=_AS_OF, question=_QUESTION, dataset_kind="synthetic"
    )


def test_backup_restore_resumes_only_reviewer_and_retains_the_frozen_packet(
    tmp_path: Path, workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _provider(monkeypatch)
    state, archive = workspace
    packet = _expected_packet(archive)

    async def scenario() -> None:
        async with _client(workspace) as client:
            original = await _interrupt_after_analyst(client, monkeypatch)
        assert calls == [_ANALYST]
        (state / "unrelated-secret.txt").write_text("test-only-unrelated-file", encoding="utf-8")
        restored = _round_trip(tmp_path, workspace)
        assert not (restored[0] / "unrelated-secret.txt").exists()
        state.rename(tmp_path / "old-state")
        archive.rename(tmp_path / "old-archive")

        def unexpected_rebuild(*args: object, **kwargs: object) -> DeskPacket:
            pytest.fail("Retry must use the already frozen operation packet")

        monkeypatch.setattr(terminal_desk, "filing_desk_packet", unexpected_rebuild)
        async with _client(restored) as restarted:
            conflict = await restarted.post(_ROUTE, json=_COMMAND | {"question": "What changed?"})
            assert conflict.status_code == 409
            response = await restarted.post(
                _ROUTE, json=_COMMAND | {"as_of": "2025-08-02T05:30:00+05:30"}
            )
            receipt = await _verify_saved(restarted, response, packet)
            assert receipt.status == "reviewed" and receipt.answer.findings[0].text == _QUOTE
            assert receipt.attempts[0] == original
            assert [attempt.model for attempt in receipt.attempts] == [_ANALYST, _REVIEWER]
            assert (await restarted.post(_ROUTE, json=_COMMAND)).content == response.content
        assert calls == [_ANALYST, _REVIEWER]

    asyncio.run(scenario())


def test_uncertain_claim_stays_blocked_after_backup_restore(
    tmp_path: Path, workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(model: str) -> None:
        assert model == _ANALYST
        raise _Interrupted("Fixture interruption before provider returned an outcome")

    calls = _provider(monkeypatch, before_reply=interrupt)

    async def scenario() -> None:
        async with _client(workspace) as client:
            assert (await client.post(_ROUTE, json=_COMMAND)).status_code >= 400
        assert calls == [_ANALYST]
        next_calls = _provider(monkeypatch)
        restored = _round_trip(tmp_path, workspace)
        async with _client(restored) as restarted:
            assert (await restarted.post(_ROUTE, json=_COMMAND)).status_code == 409
        assert not next_calls

    asyncio.run(scenario())


def test_concurrent_retry_does_not_redispatch_a_claimed_role(
    workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, release = Event(), Event()

    def wait(model: str) -> None:
        if model == _ANALYST:
            entered.set()
            assert release.wait(3)

    calls = _provider(monkeypatch, before_reply=wait)

    async def scenario() -> None:
        async with _client(workspace) as client:
            owner = asyncio.create_task(client.post(_ROUTE, json=_COMMAND))
            try:
                assert await asyncio.to_thread(entered.wait, 3)
                duplicate = asyncio.create_task(client.post(_ROUTE, json=_COMMAND))
                await asyncio.wait({duplicate}, timeout=0.15)
            finally:
                release.set()
            saved, overlapping = await asyncio.gather(owner, duplicate)
            assert saved.status_code == 201, saved.text
            assert overlapping.status_code in (201, 409), overlapping.text
            if overlapping.status_code == 201:
                assert overlapping.content == saved.content
            assert (await client.post(_ROUTE, json=_COMMAND)).content == saved.content
        assert calls == [_ANALYST, _REVIEWER]

    asyncio.run(scenario())


def _damage(path: Path, *, missing: bool) -> None:
    if missing:
        path.unlink()
    else:
        original = path.read_bytes()
        quote = _QUOTE.encode()
        path.write_bytes(
            original.replace(quote, b"X" + quote[1:], 1)
            if quote in original
            else b"Corrupted fixture journal"
        )


@pytest.mark.parametrize("missing", (False, True), ids=("corrupt", "missing"))
def test_invalid_required_journal_blocks_retry_backup_verify_and_restore(
    tmp_path: Path, workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, missing: bool
) -> None:
    calls = _provider(monkeypatch)
    paths = _track_journal_paths(monkeypatch)

    async def scenario() -> None:
        async with _client(workspace) as client:
            await _interrupt_after_analyst(client, monkeypatch)
            (journal,) = set(paths)
            assert journal.is_relative_to(workspace[0]) and journal.is_file()
            assert journal.stat().st_mode & 0o077 == 0
            bundle = tmp_path / "intact-bundle"
            saved = _backup(workspace, bundle)
            assert verify_workspace(bundle, expected_sha256=saved.manifest_sha256) == saved
            manifest_path = bundle / "manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            digest = sha256(journal.read_bytes()).hexdigest()
            (entry,) = [row for row in manifest["files"] if row["sha256"] == digest]
            copied = bundle / entry["path"]

            _damage(journal, missing=missing)
            refused = await client.post(_ROUTE, json=_COMMAND)
            assert refused.status_code in (409, 500), refused.text
            assert _QUOTE not in refused.text
            bad_backup = tmp_path / "bad-backup"
            with pytest.raises(WorkspaceBackupError):
                _backup(workspace, bad_backup)
            assert not bad_backup.exists()

            _damage(copied, missing=missing)
            if missing:
                manifest["files"].remove(entry)
                parent = copied.parent
                while parent not in (bundle / "state", bundle) and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent
            else:
                raw = copied.read_bytes()
                entry.update(size=len(raw), sha256=sha256(raw).hexdigest())
            resealed = (canonical_json(manifest) + "\n").encode()
            manifest_path.write_bytes(resealed)
            expected = sha256(resealed).hexdigest()
            with pytest.raises(WorkspaceBackupError):
                verify_workspace(bundle, expected_sha256=expected)
            refused_restore = tmp_path / "refused-restore"
            with pytest.raises(WorkspaceBackupError):
                restore_workspace(bundle, refused_restore, expected_sha256=expected)
            assert not refused_restore.exists()
        assert calls == [_ANALYST]

    asyncio.run(scenario())


def test_failed_receipt_publication_is_recovered_without_a_model_call(
    workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _provider(monkeypatch)
    published: list[DeskReceipt] = []
    packet = _expected_packet(workspace[1])

    def fail_save(
        db_path: Path, packet: DeskPacket, receipt: DeskReceipt, operation, *args, **kwargs
    ) -> None:
        published.append(receipt)
        raise sqlite3.OperationalError("Fixture receipt publication failure")

    async def scenario() -> None:
        async with _client(workspace) as client:
            with monkeypatch.context() as local:
                local.setattr(terminal_desk, "_save", fail_save)
                assert (await client.post(_ROUTE, json=_COMMAND)).status_code == 500
        (original,) = published
        assert calls == [_ANALYST, _REVIEWER]
        async with _client(workspace) as restarted:
            assert (await restarted.get(f"{_ROUTE}/{original.receipt_hash}")).status_code == 404
            recovered = await restarted.post(_ROUTE, json=_COMMAND)
            assert await _verify_saved(restarted, recovered, packet) == original
        assert calls == [_ANALYST, _REVIEWER]

    asyncio.run(scenario())


def test_completed_provider_failure_remains_explicit_and_is_never_retried(
    workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_reviewer(model: str) -> None:
        if model == _REVIEWER:
            raise DeskModelProviderError("timeout", "Sensitive fixture provider diagnostic")

    calls = _provider(monkeypatch, before_reply=fail_reviewer)

    async def scenario() -> None:
        async with _client(workspace) as client:
            failed = await client.post(_ROUTE, json=_COMMAND)
            receipt = await _verify_saved(client, failed, _expected_packet(workspace[1]))
        assert receipt.status == "failed" and receipt.error == "provider_error"
        assert [attempt.status for attempt in receipt.attempts] == ["completed", "failed"]
        assert receipt.attempts[-1].provider_code == "timeout"
        assert "Sensitive fixture provider diagnostic" not in failed.text
        assert calls == [_ANALYST, _REVIEWER]
        reopened = _provider(monkeypatch)
        async with _client(workspace) as client:
            assert (await client.post(_ROUTE, json=_COMMAND)).content == failed.content
        assert not reopened

    asyncio.run(scenario())


def test_legacy_commands_keep_their_receipt_and_pending_semantics(
    workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = {key: value for key, value in _COMMAND.items() if key != "resumable"}
    no_id = {key: value for key, value in _COMMAND.items() if key != "operation_id"}
    calls = _provider(monkeypatch)
    paths = _track_journal_paths(monkeypatch)

    def interrupt(model: str) -> None:
        raise _Interrupted("Fixture legacy interruption")

    async def scenario() -> None:
        async with _client(workspace) as client:
            assert (await client.post(_ROUTE, json=no_id)).status_code == 422
            assert not calls
            reply = await client.post(_ROUTE, json=legacy)
            assert reply.status_code == 201, reply.text
            assert (
                await client.post(_ROUTE, json=legacy | {"resumable": False})
            ).content == reply.content
            assert calls == [_ANALYST, _REVIEWER] and not paths

            pending = legacy | {"operation_id": "legacy-pending"}
            interrupted = _provider(monkeypatch, before_reply=interrupt)
            assert (await client.post(_ROUTE, json=pending)).status_code >= 400
            assert interrupted == [_ANALYST]
            later = _provider(monkeypatch)
            assert (await client.post(_ROUTE, json=pending)).status_code == 409
            assert (
                await client.post(_ROUTE, json=pending | {"resumable": True})
            ).status_code == 409
            assert not later and not paths

    asyncio.run(scenario())


def test_existing_v1_bundle_without_journals_can_still_be_verified_and_restored(
    tmp_path: Path,
) -> None:
    bundle, restored = tmp_path / "legacy", tmp_path / "restored"
    (bundle / "state").mkdir(parents=True)
    (bundle / "archive").mkdir()
    manifest = {
        "schema_version": "aegis-terminal-workspace-v1",
        "archive_kind": "synthetic",
        "absent": [
            "archive/normalized/artifact_ledger.jsonl",
            "state/filing-desk.sqlite",
            "state/paper-runs.sqlite",
            "state/reviews.sqlite",
            "state/watchlist.sqlite",
        ],
        "files": [],
    }
    data = (canonical_json(manifest) + "\n").encode()
    (bundle / "manifest.json").write_bytes(data)
    digest = sha256(data).hexdigest()
    receipt = verify_workspace(bundle, expected_sha256=digest)
    assert receipt.file_count == 0
    assert restore_workspace(bundle, restored, expected_sha256=digest) == receipt
    assert (restored / "manifest.json").read_bytes() == data
