"""Exercise original EDGAR provenance across the public workspace recovery workflow."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from runpy import run_path

import pytest

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness.desk_checkpoint import DeskCheckpoint
from aegis.harness.desk_contracts import DeskPacket
from aegis.harness.desk_evidence import filing_desk_packet
from aegis.harness.model_desk import DeskAttempt, DeskReceipt, verify_desk_receipt
from aegis.pit_data.archive import read_artifact_ledger

_HERE = Path(__file__).parent
_ORIGINAL = run_path(str(_HERE / "test_original_sec_primary.py"))
_DESK = run_path(str(_HERE / "test_terminal_desk_recovery.py"))
_BACKUP = run_path(str(_HERE / "test_terminal_backup.py"))
_COMMAND = {
    **_DESK["_COMMAND"],
    "as_of": _ORIGINAL["_CUTOFF"].isoformat(),
    "operation_id": "original-edgar-restore",
}
_ROUTE = _DESK["_ROUTE"]


@pytest.fixture
def original_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    state, archive = tmp_path / "state", tmp_path / "archive"
    _DESK["_configure"].__wrapped__(monkeypatch)
    _ORIGINAL["source"].__wrapped__(monkeypatch)
    _ORIGINAL["_ok"](_ORIGINAL["_ingest"](archive, original=True))
    return state, archive


def _round_trip(tmp_path: Path, workspace: tuple[Path, Path]) -> tuple[Path, Path]:
    bundle = tmp_path / "bundle"
    destination = tmp_path / "restored"
    captured = _BACKUP["_ok"](_BACKUP["_backup"](*workspace, bundle))
    expected = captured["manifest_sha256"]
    verify = _BACKUP["_cli"]("verify", bundle, "--sha256", expected)
    restore = _BACKUP["_cli"]("restore", bundle, destination, "--sha256", expected)
    assert _BACKUP["_ok"](verify) == _BACKUP["_ok"](restore) == captured
    return destination / "state", destination / "archive"


def _packet(archive: Path) -> DeskPacket:
    return filing_desk_packet(
        archive,
        _COMMAND["previous"],
        _COMMAND["current"],
        as_of=_ORIGINAL["_CUTOFF"],
        question=_COMMAND["question"],
        dataset_kind="synthetic",
    )


def _required_original_files(archive: Path, accession: str) -> dict[str, Path]:
    (filing,) = [
        row
        for row in read_artifact_ledger(archive / _ORIGINAL["_LEDGER"])
        if row.accession == accession
    ]
    raw = archive / "raw"
    primary_body = raw / filing.sha256[:2] / Path(filing.raw_path).name
    (derived_receipt,) = primary_body.parent.glob(
        f"{filing.sha256}.filing-original-{accession}.*.json"
    )
    (source_receipt,) = raw.glob(f"*/*.submission-{accession}.*.json")
    raw_name = Path(json.loads(source_receipt.read_bytes())["raw_uri"]).name
    return {
        "primary": primary_body.relative_to(archive),
        "derivation receipt": derived_receipt.relative_to(archive),
        "submission": source_receipt.with_name(raw_name).relative_to(archive),
        "source receipt": source_receipt.relative_to(archive),
    }


def test_original_desk_response_loss_reopens_exact_receipt_and_associated_sources(
    tmp_path: Path,
    original_workspace: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, archive = original_workspace
    calls = _DESK["_provider"](monkeypatch)
    packet = _packet(archive)
    original_compare = _ORIGINAL["_compare"](archive)

    async def scenario() -> None:
        async with _DESK["_client"](original_workspace) as client:
            submitted = await client.post(_ROUTE, json=_COMMAND)
            assert submitted.status_code == 201, submitted.text
            # Drop this first response from the caller's perspective. The test
            # retains its bytes as the independent reference for the retry.
            expected = submitted.content
            receipt = DeskReceipt.model_validate_json(expected)
            assert receipt.status == "reviewed"
            receipt_url = f"{_ROUTE}/{receipt.receipt_hash}"
            saved_packet = await client.get(f"{receipt_url}/packet")
            assert saved_packet.status_code == 200
        assert calls == [_DESK["_ANALYST"], _DESK["_REVIEWER"]]

        restored = _round_trip(tmp_path, original_workspace)
        for accession in (_COMMAND["previous"], _COMMAND["current"]):
            for relative in _required_original_files(archive, accession).values():
                assert (archive / relative).read_bytes() == (restored[1] / relative).read_bytes()
        state.rename(tmp_path / "detached-state")
        archive.rename(tmp_path / "detached-archive")
        assert _ORIGINAL["_compare"](restored[1]) == original_compare

        async with _DESK["_client"](restored) as restarted:
            conflict = await restarted.post(
                _ROUTE, json=_COMMAND | {"question": "Different operation"}
            )
            assert conflict.status_code == 409
            retried = await restarted.post(_ROUTE, json=_COMMAND)
            assert retried.status_code == 201
            assert retried.content == expected
            reopened = await restarted.get(receipt_url)
            assert reopened.status_code == 200
            assert reopened.content == expected
            recovered_packet = await restarted.get(f"{receipt_url}/packet")
            assert recovered_packet.status_code == 200
            assert recovered_packet.content == saved_packet.content
            assert DeskPacket.model_validate_json(recovered_packet.content) == packet
            verify_desk_receipt(receipt, packet)
        assert calls == [_DESK["_ANALYST"], _DESK["_REVIEWER"]]

    asyncio.run(scenario())


async def _interrupt_after_first_result(
    workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> DeskAttempt:
    complete = DeskCheckpoint.complete
    analyst_results: list[DeskAttempt] = []

    def stop(checkpoint: DeskCheckpoint, attempt: DeskAttempt, reply: str | None) -> None:
        complete(checkpoint, attempt, reply)
        if attempt.role == "analyst" and reply is not None:
            analyst_results.append(attempt)
            raise RuntimeError("Controlled interruption after the durable analyst result")

    with monkeypatch.context() as isolated:
        isolated.setattr(DeskCheckpoint, "complete", stop)
        async with _DESK["_client"](workspace) as client:
            interrupted = await client.post(_ROUTE, json=_COMMAND)
    assert interrupted.status_code >= 400, interrupted.text
    (saved,) = analyst_results
    return saved


def test_original_desk_restore_runs_only_the_next_unfinished_role(
    tmp_path: Path, original_workspace: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _DESK["_provider"](monkeypatch)
    packet = _packet(original_workspace[1])

    async def scenario() -> None:
        completed = await _interrupt_after_first_result(original_workspace, monkeypatch)
        assert calls == [_DESK["_ANALYST"]]
        restored = _round_trip(tmp_path, original_workspace)
        async with _DESK["_client"](restored) as restarted:
            resumed = await restarted.post(_ROUTE, json=_COMMAND)
            receipt = await _DESK["_verify_saved"](restarted, resumed, packet)
            assert receipt.status == "reviewed"
            assert receipt.attempts[0] == completed
        assert calls == [_DESK["_ANALYST"], _DESK["_REVIEWER"]]

    asyncio.run(scenario())


def _change_reserved_packet(state: Path) -> None:
    with closing(sqlite3.connect(state / "filing-desk.sqlite")) as database, database:
        (stored,) = database.execute(
            "SELECT evidence_json FROM filing_desk_recovery WHERE operation_id = ?",
            (_COMMAND["operation_id"],),
        ).fetchone()
        evidence = json.loads(stored)
        packet = DeskPacket.model_validate(evidence.get("packet", evidence)).model_copy(
            update={"question": "A different question with otherwise valid projected evidence."}
        )
        if "packet" in evidence:
            evidence["packet"] = packet.model_dump(mode="json")
        else:
            evidence = packet.model_dump(mode="json")
        updated = database.execute(
            "UPDATE filing_desk_recovery SET evidence_json = ?, packet_hash = ? "
            "WHERE operation_id = ?",
            (canonical_json(evidence), canonical_sha256(packet), _COMMAND["operation_id"]),
        )
        assert updated.rowcount == 1


@pytest.mark.parametrize("defect", ["submission", "source receipt", "derivation receipt", "packet"])
def test_original_desk_refuses_to_resume_after_restored_evidence_is_damaged(
    tmp_path: Path,
    original_workspace: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    defect: str,
) -> None:
    calls = _DESK["_provider"](monkeypatch)

    async def scenario() -> None:
        await _interrupt_after_first_result(original_workspace, monkeypatch)
        state, archive = _round_trip(tmp_path, original_workspace)
        assert calls == [_DESK["_ANALYST"]]
        _damage_restored(state, archive, defect)

        async with _DESK["_client"]((state, archive)) as restarted:
            refused = await restarted.post(_ROUTE, json=_COMMAND)
            assert refused.status_code in (409, 500), refused.text
        assert calls == [_DESK["_ANALYST"]]
        refused_path = tmp_path / "invalid"
        result = _BACKUP["_backup"](state, archive, refused_path)
        assert result.returncode != 0
        assert not refused_path.exists()

    asyncio.run(scenario())


def _damage_restored(state: Path, archive: Path, defect: str) -> None:
    if defect == "packet":
        _change_reserved_packet(state)
        return
    target = archive / _required_original_files(archive, _COMMAND["current"])[defect]
    if defect == "submission":
        original = target.read_bytes()
        changed = original.replace(b"Other document", b"Other Document", 1)
        assert changed != original
        target.write_bytes(changed)
    else:
        target.unlink()


@pytest.mark.parametrize(
    "defect", ["submission", "primary", "source receipt", "derivation receipt", "packet"]
)
def test_completed_original_receipt_and_packet_links_revalidate_restored_evidence(
    tmp_path: Path,
    original_workspace: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    defect: str,
) -> None:
    calls = _DESK["_provider"](monkeypatch)

    async def scenario() -> None:
        async with _DESK["_client"](original_workspace) as client:
            issued = await client.post(_ROUTE, json=_COMMAND)
            assert issued.status_code == 201
            receipt = DeskReceipt.model_validate_json(issued.content)
            assert receipt.status == "reviewed"
            receipt_url = f"{_ROUTE}/{receipt.receipt_hash}"
            packet_url = f"{receipt_url}/packet"
            packet = await client.get(packet_url)
            assert packet.status_code == 200
        assert calls == [_DESK["_ANALYST"], _DESK["_REVIEWER"]]

        restored = _round_trip(tmp_path, original_workspace)
        async with _DESK["_client"](restored) as restarted:
            for url, expected in ((receipt_url, issued.content), (packet_url, packet.content)):
                saved = await restarted.get(url)
                assert saved.status_code == 200, saved.text
                assert saved.content == expected
            _damage_restored(*restored, defect)
            blocked = [await restarted.get(url) for url in (receipt_url, packet_url)]
        assert calls == [_DESK["_ANALYST"], _DESK["_REVIEWER"]]
        assert all(response.status_code in (409, 500) for response in blocked), [
            response.status_code for response in blocked
        ]
        assert all(_DESK["_QUOTE"] not in response.text for response in blocked)

    asyncio.run(scenario())


def test_completed_original_get_refuses_coordinated_downgrade_to_legacy_packets(
    tmp_path: Path,
    original_workspace: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _DESK["_provider"](monkeypatch)

    async def scenario() -> None:
        async with _DESK["_client"](original_workspace) as client:
            issued = await client.post(_ROUTE, json=_COMMAND)
            assert issued.status_code == 201
            receipt = DeskReceipt.model_validate_json(issued.content)
            assert receipt.status == "reviewed"

        state, archive = _round_trip(tmp_path, original_workspace)
        receipt_url = f"{_ROUTE}/{receipt.receipt_hash}"
        packet_url = f"{receipt_url}/packet"
        async with _DESK["_client"]((state, archive)) as restored:
            assert (await restored.get(receipt_url)).content == issued.content
            before = await restored.get(packet_url)
            assert before.status_code == 200

            # Preserve the original operation's journal and both packet hashes.
            # Substitute valid legacy packet encodings for both source envelopes.
            with closing(sqlite3.connect(state / "filing-desk.sqlite")) as database, database:
                for table, field, value, schema in (
                    (
                        "filing_desk_recovery",
                        "operation_id",
                        _COMMAND["operation_id"],
                        "aegis-terminal-filing-evidence-v2",
                    ),
                    (
                        "filing_desk_receipts",
                        "receipt_hash",
                        receipt.receipt_hash,
                        "aegis-terminal-filing-publication-v2",
                    ),
                ):
                    (stored,) = database.execute(
                        f"SELECT evidence_json FROM {table} WHERE {field} = ?", (value,)
                    ).fetchone()
                    envelope = json.loads(stored)
                    assert envelope["schema_version"] == schema
                    packet = DeskPacket.model_validate(envelope["packet"])
                    assert canonical_sha256(packet) == receipt.packet_hash
                    assert packet == DeskPacket.model_validate_json(before.content)
                    updated = database.execute(
                        f"UPDATE {table} SET evidence_json = ? WHERE {field} = ?",
                        (canonical_json(packet), value),
                    )
                    assert updated.rowcount == 1

            _damage_restored(state, archive, "source receipt")
            blocked = [await restored.get(url) for url in (receipt_url, packet_url)]
            retry = await restored.post(_ROUTE, json=_COMMAND)
            assert retry.status_code in (409, 500), retry.text
        assert calls == [_DESK["_ANALYST"], _DESK["_REVIEWER"]]
        assert all(response.status_code in (409, 500) for response in blocked), [
            response.status_code for response in blocked
        ]
        assert all(_DESK["_QUOTE"] not in response.text for response in blocked)

    asyncio.run(scenario())
