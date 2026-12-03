from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness.desk_contracts import DeskEvidence, DeskPacket
from aegis.harness.desk_evaluation import ScriptedDeskProvider
from aegis.harness.desk_provider import DeskModelProvider, DeskModelResponse
from aegis.harness.model_desk import DeskReceipt, run_desk, verify_desk_receipt
from apps import model_desk, terminal_desk

_AS_OF = datetime(2025, 8, 1, 20, tzinfo=UTC)
_QUESTION = "What quarter-end inventory did the filing report?"
_QUOTE = "At June 30, 2025, inventories totaled $1,284 million."
_OTHER = "At June 30, 2025, accrued expenses totaled $12 million."
_FUTURE = "Future-only correction reported inventory of $9,876 million."
_LONG_ID = "sec:0000001111:0000001111-25-000031:table:inventory:" + "consolidated" * 10


def _source(source_id: str, text: str, *, future: bool = False) -> DeskEvidence:
    return DeskEvidence(
        source_id=source_id,
        available_at=_AS_OF + timedelta(minutes=1 if future else -1),
        text=text,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
    )


@pytest.fixture
def packet() -> DeskPacket:
    return DeskPacket(
        question=_QUESTION,
        as_of=_AS_OF,
        dataset_kind="synthetic",
        evidence=(
            _source(_LONG_ID, f"Inventory note. {_QUOTE}"),
            _source("repeat-inventory", _QUOTE),
            _source("other-expense", _OTHER),
            _source("future-correction", _FUTURE, future=True),
        ),
    )


class _CompactProvider:
    def __init__(self, *, accept: object = True) -> None:
        self.review_answer = accept
        self.requests: list[dict[str, Any]] = []
        self.budgets: list[int] = []
        self.contents: list[str] = []

    def complete(self, *, system: str, user: str, max_tokens: int = 384) -> DeskModelResponse:
        assert system
        payload = json.loads(user)
        self.requests.append(payload)
        self.budgets.append(max_tokens)
        assert payload["question"] == _QUESTION
        assert datetime.fromisoformat(payload["cutoff"]) == _AS_OF
        assert _FUTURE not in user and "future-correction" not in user
        catalog = {quote: alias for alias, quote in payload["rows"]}
        assert _QUOTE in catalog and _OTHER in catalog
        assert all(type(alias) is int and 1 <= alias <= 64 for alias in catalog.values())
        if "selected" in payload:
            assert payload["selected"] == [catalog[_QUOTE]]
            response = {"accept": self.review_answer}
        else:
            assert _LONG_ID not in user
            assert sum(text == _QUOTE for _, text in payload["rows"]) == 1
            response = {"select": [catalog[_QUOTE]]}
        content = canonical_json(response)
        self.contents.append(content)
        return DeskModelResponse(
            content=content,
            provider="local",
            requested_model="compact-selected-fixture",
            actual_model="compact-selected-fixture",
            prompt_tokens=20,
            completion_tokens=4,
            total_tokens=24,
        )


def test_selection_expands_exact_eligible_sources_and_verifies_review_receipt(
    packet: DeskPacket,
) -> None:
    analyst, reviewer = _CompactProvider(), _CompactProvider()
    receipt = run_desk(packet, analyst, reviewer=reviewer, response_mode="selection-v1")
    assert receipt.status == "reviewed" and receipt.error is None
    assert receipt.selection is not None and receipt.selection.protocol == "selection-v1"
    assert analyst.requests[0]["rows"] == reviewer.requests[0]["rows"]
    assert tuple(reviewer.requests[0]["selected"]) == receipt.selection.selected_aliases
    assert len(analyst.budgets) == len(reviewer.budgets) == 1
    assert 0 < analyst.budgets[0] <= 64 and 0 < reviewer.budgets[0] <= 32
    assert [stage.role for stage in receipt.attempts] == ["analyst", "reviewer"]
    assert all(stage.total_tokens == 24 for stage in receipt.attempts)
    assert [stage.response_hash for stage in receipt.attempts] == [
        hashlib.sha256(content.encode()).hexdigest()
        for content in (analyst.contents[0], reviewer.contents[0])
    ]
    (finding,) = receipt.answer.findings
    assert finding.text == _QUOTE
    assert {citation.source_id: citation.quote for citation in finding.citations} == {
        _LONG_ID: _QUOTE,
        "repeat-inventory": _QUOTE,
    }
    assert receipt.withheld_source_ids == ("future-correction",)
    verify_desk_receipt(DeskReceipt.model_validate_json(receipt.model_dump_json()), packet)

    body = receipt.model_dump(exclude={"receipt_hash", "policy_application"})
    body["answer"] = {
        "status": "answered",
        "reason": None,
        "findings": [
            {
                "text": _OTHER,
                "citations": [{"quote": _OTHER, "source_id": "other-expense"}],
            }
        ],
    }
    changed = DeskReceipt.model_validate(body | {"receipt_hash": canonical_sha256(body)})
    with pytest.raises(ValueError):
        verify_desk_receipt(changed, packet)


@pytest.mark.parametrize(
    "payload",
    [
        '{"select":[900]}',
        '{"select":[1,1]}',
        '{"select":[true]}',
        '{"select":["1"]}',
        '{"select":[1],"select":[]}',
        '{"select":[1],"reason":"mixed shapes"}',
    ],
)
def test_invalid_selection_stops_before_review(packet: DeskPacket, payload: str) -> None:
    reviewer = _CompactProvider()
    receipt = run_desk(
        packet, ScriptedDeskProvider(payload), reviewer=reviewer, response_mode="selection-v1"
    )
    assert not reviewer.requests
    assert receipt.status == "failed" and receipt.error == "invalid_model_output"
    assert receipt.answer.status == "abstained" and not receipt.answer.findings
    (attempt,) = receipt.attempts
    assert attempt.role == "analyst" and attempt.status == "failed"
    assert attempt.response_hash == hashlib.sha256(payload.encode()).hexdigest()
    verify_desk_receipt(receipt, packet)


def test_explicit_abstention_and_oversized_selection_do_not_invoke_reviewer(
    packet: DeskPacket,
) -> None:
    reviewer = _CompactProvider()
    abstained = run_desk(
        packet,
        ScriptedDeskProvider('{"select":[]}'),
        reviewer=reviewer,
        response_mode="selection-v1",
    )
    assert abstained.status == "abstained" and abstained.error is None
    assert abstained.selection is not None and abstained.selection.selected_aliases == ()
    verify_desk_receipt(abstained, packet)

    longer = packet.model_copy(
        update={
            "evidence": (
                *packet.evidence,
                *(
                    _source(f"other-{n}", f"Independent note number {n} is eligible.")
                    for n in range(8)
                ),
            )
        }
    )
    oversized = run_desk(
        longer,
        ScriptedDeskProvider('{"select":[1,2,3,4,5,6,7]}'),
        reviewer=reviewer,
        response_mode="selection-v1",
    )
    assert oversized.status == "failed" and oversized.error == "invalid_model_output"
    assert not reviewer.requests
    verify_desk_receipt(oversized, longer)


def test_reviewer_can_withhold_selection_and_must_return_a_strict_boolean(
    packet: DeskPacket,
) -> None:
    rejected = run_desk(
        packet,
        _CompactProvider(),
        reviewer=_CompactProvider(accept=False),
        response_mode="selection-v1",
    )
    assert rejected.status == "abstained" and rejected.error is None
    assert rejected.review is not None and not rejected.review.accepted
    assert rejected.answer.status == "abstained" and not rejected.answer.findings
    assert rejected.selection is not None and rejected.selection.selected_aliases
    verify_desk_receipt(rejected, packet)

    malformed = run_desk(
        packet,
        _CompactProvider(),
        reviewer=_CompactProvider(accept="true"),
        response_mode="selection-v1",
    )
    assert malformed.status == "failed" and malformed.error == "invalid_model_output"
    assert malformed.attempts[-1].role == "reviewer"
    assert not malformed.answer.findings
    verify_desk_receipt(malformed, packet)


def test_default_full_quote_receipt_preserves_legacy_hash(packet: DeskPacket) -> None:
    analyst = ScriptedDeskProvider(
        canonical_json(
            {
                "status": "answered",
                "findings": [
                    {"text": _QUOTE, "citations": [{"quote": _QUOTE, "source_id": _LONG_ID}]}
                ],
            }
        )
    )
    reviewer = ScriptedDeskProvider('{"accepted":true,"reason":"Verified the filing quote."}')
    receipt = run_desk(packet, analyst, reviewer=reviewer)
    explicit = run_desk(packet, analyst, reviewer=reviewer, response_mode="full-quote")
    assert receipt.status == explicit.status == "reviewed"
    assert receipt.answer == explicit.answer
    assert receipt.selection is None and explicit.selection is None
    fields = receipt.model_dump(exclude={"receipt_hash", "policy_application", "selection"})
    digest = canonical_sha256(fields)
    assert digest == receipt.receipt_hash
    old_bytes = canonical_json(fields | {"receipt_hash": digest})
    verify_desk_receipt(DeskReceipt.model_validate_json(old_bytes), packet)


def test_configured_cli_and_api_route_compact_output_to_separate_reviewer(
    packet: DeskPacket, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    analyst, reviewer = _CompactProvider(), _CompactProvider()

    def provider_from_env(settings: dict[str, str] | None = None) -> _CompactProvider:
        if settings is not None and settings.get("AEGIS_DESK_MODEL") == "fixture-reviewer":
            return reviewer
        return analyst

    monkeypatch.setattr(DeskModelProvider, "from_env", provider_from_env)
    monkeypatch.setenv("AEGIS_DESK_RESPONSE_MODE", "selection-v1")
    monkeypatch.setenv("AEGIS_DESK_REVIEWER_MODEL", "fixture-reviewer")
    monkeypatch.delenv("AEGIS_DESK_POLICY_RELEASE", raising=False)
    source, destination = tmp_path / "packet.json", tmp_path / "receipt.json"
    source.write_text(packet.model_dump_json(), encoding="utf-8")
    assert model_desk.main(["run", "--packet", str(source), "--out", str(destination)]) == 0
    from_cli = DeskReceipt.model_validate_json(destination.read_bytes())
    assert from_cli.selection is not None
    verify_desk_receipt(from_cli, packet)

    monkeypatch.setattr(terminal_desk, "filing_desk_packet", lambda *args, **kwargs: packet)
    app = FastAPI()
    app.include_router(
        terminal_desk.create_desk_router(
            tmp_path / "state", tmp_path / "archive", dataset_kind="synthetic"
        )
    )
    command = {
        "previous": "0000001111-24-000031",
        "current": "0000001111-25-000031",
        "as_of": _AS_OF.isoformat(),
        "question": _QUESTION,
    }
    with TestClient(app) as client:
        response = client.post("/v1/filings/desk", json=command)
        assert response.status_code == 201
        receipt = DeskReceipt.model_validate(response.json())
        assert receipt.selection is not None and receipt.answer == from_cli.answer
        assert client.get(f"/v1/filings/desk/{receipt.receipt_hash}").json() == response.json()

        monkeypatch.setenv("AEGIS_DESK_RESPONSE_MODE", "selection-typo")
        failure = client.post("/v1/filings/desk", json=command)
        assert failure.status_code == 201
        rejected = DeskReceipt.model_validate(failure.json())
        assert rejected.status == "failed" and rejected.error == "response_configuration"
        assert rejected.attempts == ()
    assert len(analyst.requests) == len(reviewer.requests) == 2
