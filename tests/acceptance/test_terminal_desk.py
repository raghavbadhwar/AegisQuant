from __future__ import annotations

import asyncio
import json
import runpy
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Event

import httpx
import pytest
from fastapi import FastAPI

from aegis.harness.desk_contracts import DeskPacket
from aegis.harness.desk_provider import DeskModelProvider, DeskModelProviderError, DeskModelResponse
from aegis.harness.model_desk import DeskReceipt, verify_desk_receipt
from apps import terminal_desk

_FOLDER = Path(__file__).resolve().parents[1] / "pit_data"
_ROUTE = "/v1/filings/desk"
_COMMAND = {
    "previous": "0000000001-24-000001",
    "current": "0000000001-25-000001",
    "as_of": "2025-08-02T00:00:00Z",
    "question": "What inventory did the company report?",
    "operation_id": "test-operation",
}


@pytest.fixture
def filing_archive(tmp_path: Path) -> Path:
    fixtures = runpy.run_path(str(_FOLDER / "test_filing_review.py"))
    archive = tmp_path / "archive"
    fixtures["_capture"](archive, fixtures["OLD"], 2024)
    fixtures["_capture"](archive, fixtures["NEW"], 2025)
    return archive


def _client(state: Path, archive: Path) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(terminal_desk.create_desk_router(state, archive, dataset_kind="synthetic"))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost")


class _Provider:
    def __init__(self) -> None:
        self.calls = 0

    def complete(self, *, system: str, user: str, max_tokens: int) -> DeskModelResponse:
        assert system and max_tokens
        self.calls += 1
        payload = json.loads(user)
        assert payload["question"] == _COMMAND["question"]
        if "candidate" in payload:
            output = {"accepted": True, "reason": "The quote directly supports the finding."}
        else:
            source = next(item for item in payload["evidence"] if "InventoryNet" in item["text"])
            quote = source["text"].split(". Filing accession", maxsplit=1)[0] + "."
            output = {
                "status": "answered",
                "findings": [
                    {
                        "text": quote,
                        "citations": [{"source_id": source["source_id"], "quote": quote}],
                    }
                ],
            }
        return DeskModelResponse(
            content=json.dumps(output),
            provider="local",
            requested_model="test-model",
            actual_model="test-model",
            prompt_tokens=40,
            completion_tokens=10,
            total_tokens=50,
        )


def test_reviewed_receipt_reopens_and_same_operation_does_not_call_model_twice(
    tmp_path: Path, filing_archive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _Provider()
    monkeypatch.setattr(DeskModelProvider, "from_env", lambda: provider)
    state = tmp_path / "state"

    async def scenario() -> None:
        async with _client(state, filing_archive) as client:
            response = await client.post(_ROUTE, json=_COMMAND)
            assert response.status_code == 201
            receipt = DeskReceipt.model_validate(response.json())
            assert receipt.status == "reviewed"
            assert len(receipt.attempts) == 2
            assert "InventoryNet" in receipt.answer.findings[0].text
            assert "evidence" not in response.json()
        async with _client(state, filing_archive) as reopened:
            read = await reopened.get(f"{_ROUTE}/{receipt.receipt_hash}")
            assert read.json() == response.json()
            same = await reopened.post(
                _ROUTE, json=_COMMAND | {"as_of": "2025-08-02T05:30:00+05:30"}
            )
            assert same.status_code == 201
            assert same.json() == response.json()
            conflict = await reopened.post(
                _ROUTE, json=_COMMAND | {"question": "What is the margin?"}
            )
            assert conflict.status_code == 409
            assert provider.calls == 2

            with closing(sqlite3.connect(state / "filing-desk.sqlite")) as db, db:
                rows = db.execute("SELECT evidence_json FROM filing_desk_receipts").fetchall()
                assert len(rows) == 1
                packet = DeskPacket.model_validate_json(rows[0][0])
                verify_desk_receipt(receipt, packet)
                db.execute("UPDATE filing_desk_receipts SET evidence_json = '{}' ")
            broken = await reopened.get(f"{_ROUTE}/{receipt.receipt_hash}")
            assert broken.status_code == 500
            assert broken.json() == {"detail": "Filing desk receipt failed integrity verification."}

    asyncio.run(scenario())


def test_configuration_failure_persists_safe_receipt_and_rejects_bad_ids(
    tmp_path: Path, filing_archive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing_provider() -> None:
        raise DeskModelProviderError("missing", "untrusted-credential-like-text")

    monkeypatch.setattr(DeskModelProvider, "from_env", missing_provider)
    state = tmp_path / "state"

    async def scenario() -> None:
        async with _client(state, filing_archive) as client:
            command = {key: value for key, value in _COMMAND.items() if key != "operation_id"}
            failed = await client.post(_ROUTE, json=command)
            assert failed.status_code == 201
            assert "untrusted-credential-like-text" not in failed.text
            receipt = DeskReceipt.model_validate(failed.json())
            assert receipt.status == "failed"
            assert receipt.error == "provider_configuration"
            assert receipt.attempts == ()
            assert (await client.get(f"{_ROUTE}/{receipt.receipt_hash}")).json() == failed.json()
            assert (await client.get(f"{_ROUTE}/{'0' * 64}")).status_code == 404
            assert (await client.get(f"{_ROUTE}/invalid-digest")).status_code == 422
            assert (
                await client.post(_ROUTE, json=command | {"provider": "nvidia"})
            ).status_code == 422
        with closing(sqlite3.connect(state / "filing-desk.sqlite")) as db:
            stored = db.execute(
                "SELECT evidence_json, receipt_json FROM filing_desk_receipts"
            ).fetchone()
            assert all("untrusted-credential-like-text" not in payload for payload in stored)

    asyncio.run(scenario())


def test_pending_operation_blocks_a_second_model_invocation(
    tmp_path: Path, filing_archive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, release = Event(), Event()

    class BlockingProvider(_Provider):
        def complete(self, *, system: str, user: str, max_tokens: int) -> DeskModelResponse:
            if self.calls == 0:
                entered.set()
                assert release.wait(timeout=5)
            return super().complete(system=system, user=user, max_tokens=max_tokens)

    provider = BlockingProvider()
    monkeypatch.setattr(DeskModelProvider, "from_env", lambda: provider)

    async def scenario() -> None:
        async with _client(tmp_path / "state", filing_archive) as client:
            running = asyncio.create_task(client.post(_ROUTE, json=_COMMAND))
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                duplicate = await client.post(_ROUTE, json=_COMMAND)
                assert duplicate.status_code == 409
                assert "no completed receipt" in duplicate.json()["detail"]
            finally:
                release.set()
            saved = await running
            assert saved.status_code == 201
            assert provider.calls == 2
            retry = await client.post(_ROUTE, json=_COMMAND)
            assert retry.json() == saved.json()
            assert provider.calls == 2

    asyncio.run(scenario())
