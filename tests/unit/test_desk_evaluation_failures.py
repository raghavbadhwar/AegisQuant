from __future__ import annotations

import json

from aegis.harness.desk_contracts import DeskAnswer, DeskReview
from aegis.harness.desk_evaluation import deterministic_extract, evaluate_desk, public_desk_cases
from aegis.harness.desk_provider import DeskModelProviderError, DeskModelResponse


class _FixtureProvider:
    def __init__(self, failure_case_ids: set[str]) -> None:
        self.failures = {
            case.packet.question for case in public_desk_cases() if case.case_id in failure_case_ids
        }
        self.answers = {
            case.packet.question: deterministic_extract(case.packet) for case in public_desk_cases()
        }

    def complete(self, *, system: str, user: str, max_tokens: int = 384) -> DeskModelResponse:
        request = json.loads(user)
        question = request["question"]
        if question in self.failures:
            raise DeskModelProviderError("transport_error", "Synthetic provider outage.")
        answer: DeskAnswer | DeskReview
        if "candidate" in request:
            answer = DeskReview(accepted=True, reason="Synthetic answer confirmed.")
        else:
            answer = self.answers[question]
        return DeskModelResponse(
            content=answer.model_dump_json(),
            provider="local",
            requested_model="synthetic-acceptance",
            actual_model="synthetic-acceptance",
            prompt_tokens=10,
            completion_tokens=4,
            total_tokens=14,
        )


def test_expected_abstention_still_requires_a_completed_research_response() -> None:
    report = evaluate_desk(_FixtureProvider({"absent-impairment", "reported-inventory"}))
    results = {row.case_id: row for row in report.scores.routed.cases}
    failed_abstention = results["absent-impairment"]
    failed_answer = results["reported-inventory"]
    deliberate = results["disputed-provision"]
    assert failed_abstention.expected_status == "abstained"
    assert failed_answer.expected_status == "answered"
    for failure in (failed_abstention, failed_answer):
        assert failure.route_status == "failed"
        assert failure.answer.status == "abstained"
        assert not failure.matches_reference
        (attempt,) = failure.attempts
        assert attempt.error == "provider_error"
        assert attempt.role == "analyst"

    assert deliberate.expected_status == deliberate.route_status == "abstained"
    assert deliberate.answer.status == "abstained" and deliberate.matches_reference
    (attempt,) = deliberate.attempts
    assert attempt.error is None and attempt.response_hash

    totals = report.scores.routed.aggregate
    assert totals.case_count == 6
    assert totals.correct_response_cases == 4
    assert totals.operational_failures == 2
    assert totals.expected_abstentions == 2
    assert totals.observed_abstentions == totals.appropriate_abstentions == 1
    assert totals.abstention_precision == 1.0
    assert totals.abstention_recall == 0.5

    measured = {(item.route, item.case_id): item for item in report.measurements}
    for case_id in (failed_abstention.case_id, failed_answer.case_id):
        measurement = measured["routed", case_id]
        assert measurement.wall_latency_ms >= 0 and measurement.model_attempts == 1
        assert measurement.prompt_tokens is None and measurement.completion_tokens is None
    assert report.scores.deterministic.aggregate.correct_response_cases == 6


def test_all_failed_requests_leave_abstention_precision_undefined() -> None:
    provider = _FixtureProvider({case.case_id for case in public_desk_cases()})
    totals = evaluate_desk(provider).scores.routed.aggregate
    assert totals.operational_failures == totals.case_count == 6
    assert totals.correct_response_cases == 0
    assert totals.expected_abstentions == 2
    assert totals.observed_abstentions == totals.appropriate_abstentions == 0
    assert totals.abstention_precision is None
    assert totals.abstention_recall == 0.0
