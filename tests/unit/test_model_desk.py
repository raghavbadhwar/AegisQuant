"""Evidence eligibility, model failures and checker behavior on bounded local inputs."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from aegis.harness.desk_contracts import DeskEvidence, DeskPacket
from aegis.harness.desk_provider import DeskModelProviderError, DeskModelResponse
from aegis.harness.model_desk import DeskReceipt, run_desk, verify_desk_receipt

CUTOFF = datetime(2026, 1, 1, tzinfo=UTC)
TEXT = "Operating cash flow reached USD 120 million."
FUTURE = "Operating cash flow subsequently reached USD 300 million."


def source(source_id: str, text: str, *, future: bool = False) -> DeskEvidence:
    return DeskEvidence(
        source_id=source_id,
        available_at=CUTOFF + timedelta(days=int(future)),
        text=text,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
    )


def packet() -> DeskPacket:
    return DeskPacket(
        question="What was operating cash flow?",
        as_of=CUTOFF,
        dataset_kind="synthetic",
        evidence=(source("snapshot-1", TEXT), source("later-2", FUTURE, future=True)),
    )


def answer(text: str = TEXT, *, source_id: str = "snapshot-1") -> dict[str, object]:
    return {
        "status": "answered",
        "findings": [{"text": text, "citations": [{"source_id": source_id, "quote": text}]}],
        "reason": None,
    }


class ScriptedModel:
    def __init__(self, *answers: object, model: str = "qualified-fixture") -> None:
        self.answers = list(answers)
        self.model = model
        self.calls: list[tuple[str, str, int]] = []

    def complete(self, *, system: str, user: str, max_tokens: int = 384) -> DeskModelResponse:
        self.calls.append((system, user, max_tokens))
        result = self.answers.pop(0)
        if isinstance(result, DeskModelProviderError):
            raise result
        return DeskModelResponse(
            content=result if isinstance(result, str) else json.dumps(result),
            provider="local",
            requested_model=self.model,
            actual_model=self.model,
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
        )


def test_independent_model_roles_only_receive_eligible_excerpts() -> None:
    analyst = ScriptedModel(answer(), model="fixture-analyst")
    reviewer = ScriptedModel(
        {"accepted": True, "reason": "Directly answers."}, model="fixture-reviewer"
    )
    inputs = packet()
    receipt = run_desk(inputs, analyst, reviewer=reviewer)
    assert receipt.status == "reviewed"
    assert receipt.answer.findings[0].text == TEXT
    assert [item.model for item in receipt.attempts] == ["fixture-analyst", "fixture-reviewer"]
    assert receipt.eligible_source_ids == ("snapshot-1",)
    assert receipt.withheld_source_ids == ("later-2",)
    for _, transcript, _ in analyst.calls + reviewer.calls:
        assert "later-2" not in transcript and FUTURE not in transcript
    assert "candidate" in reviewer.calls[0][1]
    assert analyst.calls[0][2] + reviewer.calls[0][2] == 956
    verify_desk_receipt(DeskReceipt.model_validate_json(receipt.model_dump_json()), inputs)
    with pytest.raises(ValidationError, match="hash"):
        verify_desk_receipt(receipt.model_copy(update={"packet_hash": "a" * 64}))
    with pytest.raises(ValueError, match="does not match"):
        verify_desk_receipt(receipt, inputs.model_copy(update={"question": "Different question"}))


@pytest.mark.parametrize(
    "proposal",
    [answer(FUTURE, source_id="later-2"), answer("Unquoted claim"), "not-json"],
)
def test_invalid_source_or_json_is_visible_without_model_fallback(proposal: object) -> None:
    model = ScriptedModel(proposal)
    receipt = run_desk(packet(), model)
    assert receipt.error == "invalid_model_output"
    assert receipt.status == "failed"
    assert receipt.answer.status == "abstained"
    assert len(model.calls) == 1


def test_review_rejection_abstains_and_withholds_findings() -> None:
    model = ScriptedModel(answer(), {"accepted": False, "reason": "Peer scope differs."})
    receipt = run_desk(packet(), model)
    assert receipt.error is None
    assert receipt.status == "abstained"
    assert receipt.answer.reason == "Peer scope differs."
    assert not receipt.answer.findings


def test_blank_or_coerced_review_is_a_recorded_model_failure() -> None:
    model = ScriptedModel(answer(), {"accepted": "yes", "reason": " "})
    receipt = run_desk(packet(), model)
    assert receipt.error == "invalid_model_output"
    assert receipt.attempts[-1].role == "reviewer"


def test_empty_packet_stops_without_any_model_calls() -> None:
    model = ScriptedModel()
    receipt = run_desk(packet().model_copy(update={"evidence": ()}), model)
    assert receipt.status == "abstained"
    assert not receipt.attempts
    assert not model.calls


def test_transport_failure_preserves_safe_code_without_message() -> None:
    model = ScriptedModel(DeskModelProviderError("timeout", "private provider detail"))
    receipt = run_desk(packet(), model)
    assert receipt.error == "provider_error"
    assert receipt.attempts[0].provider_code == "timeout"
    assert "private provider detail" not in receipt.model_dump_json()
