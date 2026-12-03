from __future__ import annotations

import hashlib
import json
import stat
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Never

import pytest

from aegis.contracts import canonical_json
from aegis.harness.desk_contracts import DeskEvidence, DeskPacket
from aegis.harness.desk_provider import DeskModelProvider, DeskModelProviderError, DeskModelResponse
from aegis.harness.model_desk import DeskReceipt
from apps import model_desk

AS_OF = datetime(2025, 7, 1, 20, tzinfo=UTC)
QUOTE = "Reported inventory was 120 USD."


@pytest.fixture
def packet() -> DeskPacket:
    return DeskPacket(
        question="What was reported inventory?",
        as_of=AS_OF,
        dataset_kind="synthetic",
        evidence=(
            DeskEvidence(
                source_id="illustrative-inventory",
                available_at=AS_OF,
                text=QUOTE,
                content_hash=hashlib.sha256(QUOTE.encode()).hexdigest(),
            ),
        ),
    )


class _FixtureProvider:
    def __init__(self) -> None:
        self.calls = 0

    def complete(self, *, system: str, user: str, max_tokens: int = 384) -> DeskModelResponse:
        self.calls += 1
        payload = json.loads(user)
        assert system
        assert max_tokens > 0
        if "candidate" in payload:
            result = {"accepted": True, "reason": "The quote gives the requested figure."}
        else:
            result = {
                "status": "answered",
                "findings": [
                    {
                        "text": QUOTE,
                        "citations": [
                            {"source_id": "illustrative-inventory", "quote": QUOTE},
                        ],
                    }
                ],
            }
        return DeskModelResponse(
            content=canonical_json(result),
            provider="local",
            requested_model="test-model",
            actual_model="test-model",
            prompt_tokens=25,
            completion_tokens=9,
            total_tokens=34,
        )


def test_cli_preserves_reviewed_receipt_and_verifies_without_provider(
    tmp_path: Path,
    packet: DeskPacket,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "packet.json"
    source.write_text(canonical_json(packet), encoding="utf-8")
    receipt_path = tmp_path / "receipt.json"
    provider = _FixtureProvider()
    monkeypatch.setattr(DeskModelProvider, "from_env", lambda: provider)
    run = ["run", "--packet", str(source), "--out", str(receipt_path)]
    assert model_desk.main(run) == 0
    assert provider.calls == 2
    saved = receipt_path.read_text(encoding="utf-8")
    assert saved == capsys.readouterr().out
    receipt = DeskReceipt.model_validate_json(saved)
    assert receipt.status == "reviewed"
    assert receipt.answer.findings[0].text == QUOTE
    assert stat.S_IMODE(receipt_path.stat().st_mode) == 0o600

    with pytest.raises(SystemExit) as refused:
        model_desk.main(run)
    assert refused.value.code == 2
    assert "new output path" in capsys.readouterr().err
    assert provider.calls == 2
    assert receipt_path.read_text(encoding="utf-8") == saved

    verify = ["verify", str(receipt_path), "--packet", str(source)]
    assert model_desk.main(verify) == 0
    assert json.loads(capsys.readouterr().out) == {
        "verified": True,
        "receipt_hash": receipt.receipt_hash,
        "status": "reviewed",
        "error": None,
    }
    source.write_text(canonical_json(packet.model_copy(update={"question": "Changed?"})))
    with pytest.raises(SystemExit) as unmatched:
        model_desk.main(verify)
    assert unmatched.value.code == 2
    assert "integrity verification" in capsys.readouterr().err
    assert provider.calls == 2


def test_cli_records_configuration_failure_without_sensitive_details(
    tmp_path: Path,
    packet: DeskPacket,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_configuration() -> Never:
        raise DeskModelProviderError("missing_configuration", "untrusted-credential-like-text")

    source, destination = tmp_path / "packet.json", tmp_path / "failed.json"
    source.write_text(canonical_json(packet), encoding="utf-8")
    monkeypatch.setattr(DeskModelProvider, "from_env", fail_configuration)
    assert model_desk.main(["run", "--packet", str(source), "--out", str(destination)]) == 1
    first = capsys.readouterr()
    contents = destination.read_text(encoding="utf-8")
    assert first.out == contents
    assert "untrusted-credential-like-text" not in first.out + first.err
    receipt = DeskReceipt.model_validate_json(contents)
    assert receipt.error == "provider_configuration"
    assert receipt.attempts == ()
    assert model_desk.main(["verify", str(destination)]) == 0
    assert json.loads(capsys.readouterr().out)["error"] == "provider_configuration"


@pytest.mark.requires_loopback
def test_cli_runs_two_configured_models_through_loopback_http(
    tmp_path: Path, packet: DeskPacket, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "packet.json"
    receipt_path = tmp_path / "receipt.json"
    source.write_text(packet.model_dump_json())
    fixture = _FixtureProvider()
    calls = []

    class ScriptedEndpoint(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/v1/chat/completions"
            calls.append(request["model"])
            messages = request["messages"]
            scripted = fixture.complete(
                system=messages[0]["content"],
                user=messages[1]["content"],
                max_tokens=request["max_tokens"],
            )
            body = canonical_json(
                {
                    "model": request["model"],
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": scripted.content},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 25, "completion_tokens": 9, "total_tokens": 34},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    with HTTPServer(("127.0.0.1", 0), ScriptedEndpoint) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            monkeypatch.setenv("AEGIS_DESK_PROVIDER", "local")
            monkeypatch.setenv("AEGIS_DESK_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
            monkeypatch.setenv("AEGIS_DESK_MODEL", "fixture-analyst")
            monkeypatch.setenv("AEGIS_DESK_REVIEWER_MODEL", "fixture-reviewer")
            monkeypatch.delenv("AEGIS_DESK_EXPECTED_MODEL", raising=False)
            monkeypatch.delenv("AEGIS_DESK_REVIEWER_EXPECTED_MODEL", raising=False)
            assert (
                model_desk.main(["run", "--packet", str(source), "--out", str(receipt_path)]) == 0
            )
        finally:
            server.shutdown()
            thread.join()
    assert calls == ["fixture-analyst", "fixture-reviewer"]
    receipt = DeskReceipt.model_validate_json(receipt_path.read_bytes())
    assert receipt.status == "reviewed"
    assert [attempt.model for attempt in receipt.attempts] == calls
    assert sum(attempt.total_tokens or 0 for attempt in receipt.attempts) == 68
