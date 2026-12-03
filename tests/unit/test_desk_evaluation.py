from __future__ import annotations

import json
from typing import Any

import pytest

from aegis.harness.desk_contracts import DeskAnswer
from aegis.harness.desk_evaluation import (
    DeskScoreReceipt,
    evaluate_desk,
    main,
    public_desk_cases,
)
from aegis.harness.desk_provider import DeskModelResponse


def test_scripted_benchmark_freezes_scores_and_exercises_actual_guards() -> None:
    report = evaluate_desk()
    assert report.scores == evaluate_desk().scores
    assert DeskScoreReceipt.model_validate_json(report.scores.model_dump_json()) == report.scores
    assert report.scores.dataset_kind == "synthetic"
    baseline, routed = report.scores.deterministic, report.scores.routed
    assert baseline.aggregate.correct_response_cases == baseline.aggregate.case_count == 6
    assert baseline.aggregate.mean_requested_evidence_recall == 1.0
    assert baseline.aggregate.grounded_quotes == baseline.aggregate.total_quotes == 5
    assert baseline.aggregate.abstention_precision == baseline.aggregate.abstention_recall == 1.0
    assert routed.aggregate.correct_response_cases == 3
    assert routed.aggregate.mean_requested_evidence_recall == 0.375
    assert routed.aggregate.appropriate_abstentions == 1
    assert routed.aggregate.expected_abstentions == 2
    assert routed.aggregate.abstention_recall == 0.5
    assert routed.aggregate.operational_failures == 2

    by_id = {row.case_id: row for row in routed.cases}
    for case_id in ("future-amendment", "incorrect-quotation"):
        rejected = by_id[case_id]
        assert rejected.route_status == "failed"
        assert rejected.answer.status == "abstained" and not rejected.answer.findings
        (attempt,) = rejected.attempts
        assert attempt.role == "analyst" and attempt.error == "invalid_model_output"

    conflict = by_id["disputed-provision"]
    assert conflict.route_status == "reviewed"
    assert conflict.grounded_findings == conflict.grounded_quotes == 1
    assert not conflict.matches_reference
    assert by_id["absent-impairment"].route_status == "abstained"
    assert by_id["absent-impairment"].matches_reference
    assert by_id["corroborated-target"].requested_evidence_recall == 0.5
    assert len(report.measurements) == 12
    assert all(
        item.wall_latency_ms >= 0 and item.inference_cost_usd == 0 for item in report.measurements
    )


def test_explicit_provider_receives_eligible_evidence_and_reports_usage() -> None:
    class Stub:
        def __init__(self) -> None:
            self.inputs: list[dict[str, Any]] = []

        def complete(self, *, system: str, user: str, max_tokens: int = 384) -> DeskModelResponse:
            self.inputs.append(json.loads(user))
            return DeskModelResponse(
                content=DeskAnswer(
                    status="abstained", reason="Fixture abstention."
                ).model_dump_json(),
                provider="local",
                requested_model="selected-fixture",
                actual_model="resolved-fixture",
                prompt_tokens=20,
                completion_tokens=4,
                total_tokens=24,
            )

    provider = Stub()
    report = evaluate_desk(provider)
    future = provider.inputs[2]
    assert future["question"] == public_desk_cases()[2].packet.question
    assert {item["source_id"] for item in future["evidence"]} == {
        "receivables-original",
        "payables-note",
    }
    assert report.scores.script_hash is None
    assert report.scores.routed.cases[2].attempts[0].model == "resolved-fixture"
    measurements = [item for item in report.measurements if item.route == "routed"]
    assert len(measurements) == 6
    assert all(item.prompt_tokens == 20 and item.completion_tokens == 4 for item in measurements)
    assert all(item.inference_cost_usd is None for item in measurements)


def test_scores_only_cli_outputs_validated_receipt(capsys: pytest.CaptureFixture[str]) -> None:
    main(["--scores-only"])
    receipt = DeskScoreReceipt.model_validate_json(capsys.readouterr().out)
    assert receipt == evaluate_desk().scores
