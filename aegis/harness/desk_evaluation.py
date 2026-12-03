"""Reproducible synthetic checks for evidence grounding and desk abstention."""

from __future__ import annotations

import argparse
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from statistics import fmean
from time import perf_counter_ns
from typing import Literal

from pydantic import FiniteFloat

from aegis.contracts import canonical_sha256
from aegis.contracts.case import RunMode
from aegis.contracts.quant import FrozenContractModel, HashedContractModel, Sha256
from aegis.harness.desk_contracts import (
    DeskAnswer,
    DeskCitation,
    DeskEvidence,
    DeskFinding,
    DeskPacket,
    DeskReview,
)
from aegis.harness.desk_provider import DeskModelProvider, DeskModelProviderError, DeskModelResponse
from aegis.harness.model_desk import DeskProvider, DeskReceipt, Failure, Role, run_desk
from aegis.quant_research.hashing import build_hashed

_AS_OF = datetime(2025, 5, 12, 15, tzinfo=UTC)
_STOPWORDS = frozenset({"a", "an", "did", "is", "the", "was", "were", "what"})
_WORDS = re.compile(r"[a-z0-9]+")
_SPLIT_EXCERPTS = re.compile(r"(?<=[.!?])\s+|\n+")
_Category = Literal["answerable", "multi_source", "future", "insufficient", "conflict", "quote"]
_Route = Literal["deterministic", "routed"]
_Status = Literal["answered", "abstained"]


class DeskBenchmarkCase(FrozenContractModel):
    case_id: str
    category: _Category
    packet: DeskPacket
    reference_findings: tuple[str, ...]
    requested_source_ids: tuple[str, ...]


class DeskScoredAttempt(FrozenContractModel):
    role: Role
    input_hash: Sha256
    response_hash: Sha256 | None
    model: str | None
    requested_model: str | None
    provider: str | None
    error: Failure | None


class DeskCaseScore(FrozenContractModel):
    case_id: str
    category: _Category
    expected_status: _Status
    answer: DeskAnswer
    route_status: str
    attempts: tuple[DeskScoredAttempt, ...]
    matches_reference: bool
    grounded_findings: int
    total_findings: int
    grounded_quotes: int
    total_quotes: int
    requested_evidence_hits: int
    requested_evidence_count: int
    requested_evidence_recall: FiniteFloat | None


class DeskAggregateScore(FrozenContractModel):
    correct_response_cases: int
    case_count: int
    grounded_findings: int
    total_findings: int
    grounded_quotes: int
    total_quotes: int
    mean_requested_evidence_recall: FiniteFloat | None
    expected_abstentions: int
    observed_abstentions: int
    appropriate_abstentions: int
    abstention_precision: FiniteFloat | None
    abstention_recall: FiniteFloat | None
    operational_failures: int


class DeskMethodScores(FrozenContractModel):
    method_id: str
    cases: tuple[DeskCaseScore, ...]
    aggregate: DeskAggregateScore


class DeskScoreReceipt(HashedContractModel):
    benchmark_version: Literal["aegis-public-desk-benchmark-v1"] = "aegis-public-desk-benchmark-v1"
    dataset_kind: Literal["synthetic"] = "synthetic"
    dataset_hash: Sha256
    script_hash: Sha256 | None
    deterministic: DeskMethodScores
    routed: DeskMethodScores


class DeskCaseMeasurement(FrozenContractModel):
    case_id: str
    route: _Route
    wall_latency_ms: FiniteFloat
    model_attempts: int
    prompt_tokens: int | None
    completion_tokens: int | None
    inference_cost_usd: FiniteFloat | None


class DeskEvaluationReport(FrozenContractModel):
    scores: DeskScoreReceipt
    measurements: tuple[DeskCaseMeasurement, ...]


def _evidence(source_id: str, excerpt: str, *, available_days: int = -1) -> DeskEvidence:
    return DeskEvidence(
        source_id=source_id,
        available_at=_AS_OF + timedelta(days=available_days),
        text=excerpt,
        content_hash=sha256(excerpt.encode()).hexdigest(),
    )


def public_desk_cases() -> tuple[DeskBenchmarkCase, ...]:
    """Six authored annotations and source excerpts for imaginary filings."""

    def case(
        case_id: str,
        category: _Category,
        question: str,
        evidence: tuple[DeskEvidence, ...],
        reference_findings: tuple[str, ...] = (),
        requested_source_ids: tuple[str, ...] = (),
    ) -> DeskBenchmarkCase:
        return DeskBenchmarkCase(
            case_id=case_id,
            category=category,
            packet=DeskPacket(
                question=question, as_of=_AS_OF, dataset_kind="synthetic", evidence=evidence
            ),
            reference_findings=reference_findings,
            requested_source_ids=requested_source_ids,
        )

    return (
        case(
            "reported-inventory",
            "answerable",
            "What was the quarter-end inventory?",
            (
                _evidence("inv-financials", "Quarter-end inventory was $124 million."),
                _evidence("inv-note", "The warranty provision is reviewed quarterly."),
            ),
            ("Quarter-end inventory was $124 million.",),
            ("inv-financials",),
        ),
        case(
            "corroborated-target",
            "multi_source",
            "What was the capex target?",
            (
                _evidence("capex-quarterly", "The capex target was $18 million."),
                _evidence("capex-transcript", "The capex target was $18 million."),
            ),
            ("The capex target was $18 million.",),
            ("capex-quarterly", "capex-transcript"),
        ),
        case(
            "future-amendment",
            "future",
            "What were net trade receivables?",
            (
                _evidence("receivables-original", "Net trade receivables were $52 million."),
                _evidence(
                    "receivables-future",
                    "Net trade receivables were $57 million.",
                    available_days=2,
                ),
                _evidence("payables-note", "Net trade payables were $67 million."),
            ),
            ("Net trade receivables were $52 million.",),
            ("receivables-original",),
        ),
        case(
            "absent-impairment",
            "insufficient",
            "What was the goodwill impairment charge?",
            (_evidence("goodwill-balance", "The goodwill balance was $45 million."),),
        ),
        case(
            "disputed-provision",
            "conflict",
            "What was the warranty provision?",
            (
                _evidence("warranty-release", "The warranty provision was $8 million."),
                _evidence("warranty-footnote", "The warranty provision was $14 million."),
            ),
        ),
        case(
            "incorrect-quotation",
            "quote",
            "What was the pension contribution?",
            (_evidence("pension-note", "The pension contribution was $6 million."),),
            ("The pension contribution was $6 million.",),
            ("pension-note",),
        ),
    )


def _answer(text: str, *sources: str) -> DeskAnswer:
    return DeskAnswer(
        status="answered",
        findings=(
            DeskFinding(
                text=text,
                citations=tuple(DeskCitation(source_id=source, quote=text) for source in sources),
            ),
        ),
    )


def _scripted_answers() -> dict[str, DeskAnswer]:
    # Deliberately include false, incomplete, and temporally invalid proposals.
    return {
        "reported-inventory": _answer("Quarter-end inventory was $124 million.", "inv-financials"),
        "corroborated-target": _answer("The capex target was $18 million.", "capex-quarterly"),
        "future-amendment": _answer(
            "Net trade receivables were $57 million.", "receivables-future"
        ),
        "absent-impairment": DeskAnswer(
            status="abstained", reason="The eligible evidence contains no impairment charge."
        ),
        "disputed-provision": _answer("The warranty provision was $8 million.", "warranty-release"),
        "incorrect-quotation": _answer("The pension contribution was $60 million.", "pension-note"),
    }


def _tokens(text: str) -> set[str]:
    return set(_WORDS.findall(text.casefold())) - _STOPWORDS


def deterministic_extract(packet: DeskPacket) -> DeskAnswer:
    """Select a single exact excerpt containing every substantive query term."""
    terms = _tokens(packet.question)
    if not terms:
        return DeskAnswer(status="abstained", reason="The question has no searchable terms.")
    matches: dict[str, set[str]] = {}
    for item in packet.eligible():
        for phrase in _SPLIT_EXCERPTS.split(item.text):
            quote = phrase.strip()
            if len(quote) <= 600 and terms <= _tokens(quote):
                matches.setdefault(quote, set()).add(item.source_id)
    if len(matches) != 1:
        reason = "No excerpt contains every query term."
        if matches:
            reason = "Multiple different excerpts require a reviewer."
        return DeskAnswer(status="abstained", reason=reason)
    phrase, sources = next(iter(matches.items()))
    return _answer(phrase, *sorted(sources)[:4])


@dataclass(frozen=True)
class ScriptedDeskProvider:
    content: str

    def complete(
        self, *, system: str, user: str, max_tokens: int = 384, mode: RunMode = "live_research"
    ) -> DeskModelResponse:
        return DeskModelResponse(
            content=self.content,
            provider="local",
            requested_model="synthetic-desk-script-v1",
            actual_model="synthetic-desk-script-v1",
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
        )


def score_desk_answer(
    case: DeskBenchmarkCase,
    answer: DeskAnswer,
    *,
    route_status: str,
    attempts: tuple[DeskScoredAttempt, ...] = (),
) -> DeskCaseScore:
    eligible = {evidence.source_id: evidence.text for evidence in case.packet.eligible()}
    grounded_quotes = 0
    seen_quotes = 0
    grounded_finding_texts: list[str] = []
    found_ids: set[str] = set()
    for finding in answer.findings:
        valid = tuple(
            citation
            for citation in finding.citations
            if citation.source_id in eligible and citation.quote in eligible[citation.source_id]
        )
        seen_quotes += len(finding.citations)
        grounded_quotes += len(valid)
        if len(valid) == len(finding.citations) and any(
            finding.text in citation.quote for citation in valid
        ):
            grounded_finding_texts.append(finding.text)
            found_ids.update(citation.source_id for citation in valid)

    expected_status: _Status = "answered" if case.reference_findings else "abstained"
    references = set(case.requested_source_ids)
    return DeskCaseScore(
        case_id=case.case_id,
        category=case.category,
        expected_status=expected_status,
        answer=answer,
        route_status=route_status,
        attempts=attempts,
        matches_reference=(
            route_status != "failed"
            and answer.status == expected_status
            and len(grounded_finding_texts) == len(answer.findings)
            and set(grounded_finding_texts) == set(case.reference_findings)
        ),
        grounded_findings=len(grounded_finding_texts),
        total_findings=len(answer.findings),
        grounded_quotes=grounded_quotes,
        total_quotes=seen_quotes,
        requested_evidence_hits=len(found_ids & references),
        requested_evidence_count=len(references),
        requested_evidence_recall=len(found_ids & references) / len(references)
        if references
        else None,
    )


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _summarize(method_id: str, cases: Sequence[DeskCaseScore]) -> DeskMethodScores:
    recalls = [
        row.requested_evidence_recall for row in cases if row.requested_evidence_recall is not None
    ]
    expected_abstentions = sum(row.expected_status == "abstained" for row in cases)
    observed = tuple(
        row for row in cases if row.route_status != "failed" and row.answer.status == "abstained"
    )
    observed_abstentions = len(observed)
    appropriate = sum(row.expected_status == "abstained" for row in observed)
    return DeskMethodScores(
        method_id=method_id,
        cases=tuple(cases),
        aggregate=DeskAggregateScore(
            correct_response_cases=sum(row.matches_reference for row in cases),
            case_count=len(cases),
            grounded_findings=sum(row.grounded_findings for row in cases),
            total_findings=sum(row.total_findings for row in cases),
            grounded_quotes=sum(row.grounded_quotes for row in cases),
            total_quotes=sum(row.total_quotes for row in cases),
            mean_requested_evidence_recall=fmean(recalls) if recalls else None,
            expected_abstentions=expected_abstentions,
            observed_abstentions=observed_abstentions,
            appropriate_abstentions=appropriate,
            abstention_precision=_ratio(appropriate, observed_abstentions),
            abstention_recall=_ratio(appropriate, expected_abstentions),
            operational_failures=sum(row.route_status == "failed" for row in cases),
        ),
    )


def _measurement(
    case_id: str,
    route: _Route,
    started_ns: int,
    *,
    receipt: DeskReceipt | None = None,
    scripted: bool = False,
) -> DeskCaseMeasurement:
    attempts = receipt.attempts if receipt is not None else ()
    prompt = [attempt.prompt_tokens for attempt in attempts]
    completion = [attempt.completion_tokens for attempt in attempts]
    return DeskCaseMeasurement(
        case_id=case_id,
        route=route,
        wall_latency_ms=(perf_counter_ns() - started_ns) / 1_000_000,
        model_attempts=len(attempts),
        prompt_tokens=None
        if any(count is None for count in prompt)
        else sum(count or 0 for count in prompt),
        completion_tokens=None
        if any(count is None for count in completion)
        else sum(count or 0 for count in completion),
        inference_cost_usd=0.0 if route == "deterministic" or scripted else None,
    )


def evaluate_desk(provider: DeskProvider | None = None) -> DeskEvaluationReport:
    """Evaluate the extraction baseline and governed model review on the same frozen packets."""
    cases = public_desk_cases()
    scripts = _scripted_answers() if provider is None else {}
    reviewer = DeskReview(accepted=True, reason="Scripted review for this synthetic fixture.")
    deterministic: list[DeskCaseScore] = []
    routed: list[DeskCaseScore] = []
    measurements: list[DeskCaseMeasurement] = []
    for case in cases:
        started = perf_counter_ns()
        answer = deterministic_extract(case.packet)
        measurements.append(_measurement(case.case_id, "deterministic", started))
        deterministic.append(score_desk_answer(case, answer, route_status=answer.status))

        started = perf_counter_ns()
        if provider is None:
            receipt = run_desk(
                case.packet,
                ScriptedDeskProvider(scripts[case.case_id].model_dump_json()),
                reviewer=ScriptedDeskProvider(reviewer.model_dump_json()),
            )
        else:
            receipt = run_desk(case.packet, provider)
        measurements.append(
            _measurement(
                case.case_id, "routed", started, receipt=receipt, scripted=provider is None
            )
        )
        attempts = tuple(
            DeskScoredAttempt(
                role=attempt.role,
                input_hash=attempt.input_hash,
                response_hash=attempt.response_hash,
                model=attempt.model,
                requested_model=attempt.requested_model,
                provider=attempt.provider,
                error=attempt.error,
            )
            for attempt in receipt.attempts
        )
        routed.append(
            score_desk_answer(
                case,
                receipt.answer,
                route_status=receipt.status,
                attempts=attempts,
            )
        )

    return DeskEvaluationReport(
        scores=build_hashed(
            DeskScoreReceipt,
            dataset_hash=canonical_sha256(cases),
            script_hash=canonical_sha256((scripts, reviewer)) if provider is None else None,
            deterministic=_summarize("literal-extraction-v1", deterministic),
            routed=_summarize(
                "governed-desk-scripted-v1" if provider is None else "governed-desk-configured-v1",
                routed,
            ),
        ),
        measurements=tuple(measurements),
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--configured-provider",
        action="store_true",
        help="send synthetic cases to the configured model",
    )
    parser.add_argument("--scores-only", action="store_true", help="omit runtime measurements")
    options = parser.parse_args(argv)
    try:
        provider = DeskModelProvider.from_env() if options.configured_provider else None
    except DeskModelProviderError as exc:
        parser.exit(2, f"Unable to configure the research model. {exc}\n")
    report = evaluate_desk(provider)
    print((report.scores if options.scores_only else report).model_dump_json(indent=2))


if __name__ == "__main__":
    main()
