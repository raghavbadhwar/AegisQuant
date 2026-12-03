"""Replay and compare filing research routes against frozen, independently authored labels."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError, model_validator

from aegis.contracts import canonical_json
from aegis.contracts.quant import FrozenContractModel, HashedContractModel, Sha256
from aegis.harness.desk_contracts import DeskAnswer, DeskPacket, verify_desk_answer
from aegis.harness.desk_evaluation import deterministic_extract
from aegis.harness.desk_native_completions import (
    NATIVE_COMPLETION_SCHEMA,
    NativeCompletionApproval,
    NativeCompletionEvidence,
    NativeCompletionManifest,
    build_tradingagents_completion_manifest,
    check_native_json_members,
)
from aegis.harness.desk_native_qualification import (
    MAX_NATIVE_TRACE_BYTES,
    NATIVE_FAILURE_SCHEMA,
    NativeFailureManifest,
    build_tradingagents_failure_manifest,
)
from aegis.harness.model_desk import DeskReceipt, verify_desk_receipt
from aegis.quant_research.hashing import build_hashed

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"\S")]
DatasetKind = Literal["synthetic", "archived", "user_provided"]
ReferenceContext = Literal["clean", "contradictory"]
Outcome = Literal[
    "exact_match",
    "incomplete",
    "unsupported_assertion",
    "unnecessary_abstention",
    "valid_abstention",
    "operating_failure",
]
Change = Literal["improved", "regressed", "unchanged"]
_DETERMINISTIC_ID = "literal-extraction-v1"
_CORRECT = frozenset({"exact_match", "valid_abstention"})


class QualificationCase(HashedContractModel):
    case_id: Identifier
    packet: DeskPacket
    reference: DeskAnswer
    reviewer_id: Identifier
    context: ReferenceContext = "clean"

    @model_validator(mode="after")
    def check_reference(self) -> QualificationCase:
        if not self.packet.evidence:
            raise ValueError("Qualification cases must contain frozen evidence.")
        verify_desk_answer(self.packet, self.reference)
        return self


class QualificationSuite(HashedContractModel):
    suite_id: Identifier
    dataset_kind: DatasetKind
    cases: Annotated[tuple[QualificationCase, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def check_cases(self) -> QualificationSuite:
        case_ids: set[str] = set()
        source_ids: set[str] = set()
        excerpt_hashes: set[str] = set()
        for case in self.cases:
            if case.packet.dataset_kind != self.dataset_kind:
                raise ValueError("Qualification cases must match the suite dataset kind.")
            current_ids = {item.source_id for item in case.packet.evidence}
            current_hashes = {item.content_hash for item in case.packet.evidence}
            if (
                case.case_id in case_ids
                or source_ids & current_ids
                or excerpt_hashes & current_hashes
            ):
                raise ValueError("Qualification cases must not overlap in IDs or evidence.")
            case_ids.add(case.case_id)
            source_ids.update(current_ids)
            excerpt_hashes.update(current_hashes)
        return self


class QualificationOutcome(FrozenContractModel):
    case_id: Identifier
    receipt: DeskReceipt


class QualificationManifest(HashedContractModel):
    route_id: Identifier
    outcomes: Annotated[tuple[QualificationOutcome, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def check_outcomes(self) -> QualificationManifest:
        if self.route_id == _DETERMINISTIC_ID:
            raise ValueError("The extraction baseline has a reserved route ID.")
        if len({item.case_id for item in self.outcomes}) != len(self.outcomes) or len(
            {item.receipt.receipt_hash for item in self.outcomes}
        ) != len(self.outcomes):
            raise ValueError("A receipt manifest contains duplicate outcomes.")
        return self


class QualificationUsage(FrozenContractModel):
    model_attempts: int
    prompt_tokens_reported: int
    completion_tokens_reported: int
    latency_attempts_reported: int
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: float | None


class QualificationCaseResult(FrozenContractModel):
    outcome: Outcome
    receipt_hash: Sha256 | None
    missing_findings: tuple[str, ...]
    missing_source_ids: tuple[str, ...]
    unsupported_findings: tuple[str, ...]
    usage: QualificationUsage


class QualificationPair(FrozenContractModel):
    case_id: Identifier
    case_hash: Sha256
    context: ReferenceContext
    reference_status: Literal["answered", "abstained"]
    left: QualificationCaseResult
    right: QualificationCaseResult
    change: Change


class QualificationCounts(FrozenContractModel):
    case_count: int
    correct_cases: int
    exact_matches: int
    incomplete: int
    unsupported_assertions: int
    unnecessary_abstentions: int
    valid_abstentions: int
    operating_failures: int


class QualificationRouteSummary(FrozenContractModel):
    route_id: Identifier
    manifest_hash: Sha256 | None
    overall: QualificationCounts
    clean: QualificationCounts
    contradictory: QualificationCounts
    usage: QualificationUsage


class QualificationReport(HashedContractModel):
    schema_version: Literal["aegis-paired-desk-v1"] = "aegis-paired-desk-v1"
    suite_id: Identifier
    suite_hash: Sha256
    dataset_kind: DatasetKind
    case_count: int
    evidence_scope: Literal["synthetic_only", "operator_declared_archive", "user_provided"]
    sample_size_note: str = (
        "Counts describe this frozen sample. Its size and coverage do not establish "
        "population-level quality. Synthetic cases provide no real-filing quality evidence."
    )
    left: QualificationRouteSummary
    right: QualificationRouteSummary
    cases: tuple[QualificationPair, ...]
    improved: int
    regressed: int
    unchanged: int


Route = (
    QualificationManifest
    | NativeFailureManifest
    | NativeCompletionManifest
    | Literal["deterministic"]
)
Side = Literal["left", "right"]


@dataclass(frozen=True)
class _BoundNativeOutcome:
    answer: DeskAnswer | None
    usage: QualificationUsage
    receipt_hash: Sha256 | None = None


def _bind_completion(
    case: QualificationCase, evidence: NativeCompletionEvidence, approval: NativeCompletionApproval
) -> _BoundNativeOutcome:
    result = evidence.verify_packet(case.packet, approval)
    return _BoundNativeOutcome(
        answer=result.answer,
        receipt_hash=evidence.trace_sha256,
        usage=QualificationUsage(
            model_attempts=result.model_attempts,
            prompt_tokens_reported=result.model_attempts,
            completion_tokens_reported=result.model_attempts,
            latency_attempts_reported=result.model_attempts,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            latency_ms=result.latency_ms,
        ),
    )


def _bind_receipts(
    suite: QualificationSuite, manifest: QualificationManifest
) -> dict[str, DeskReceipt]:
    receipts = {item.case_id: item.receipt for item in manifest.outcomes}
    missing = {case.case_id for case in suite.cases} - receipts.keys()
    unknown = receipts.keys() - {case.case_id for case in suite.cases}
    if missing or unknown:
        raise ValueError(
            f"Route {manifest.route_id} has missing cases {sorted(missing)} "
            f"and unknown cases {sorted(unknown)}."
        )
    for case in suite.cases:
        verify_desk_receipt(receipts[case.case_id], case.packet)
    return receipts


def _bind_route(
    suite: QualificationSuite, route: Route
) -> Mapping[str, DeskReceipt | _BoundNativeOutcome]:
    if route == "deterministic":
        return {}
    if isinstance(route, QualificationManifest):
        return _bind_receipts(suite, route)
    observed_cases = {item.case_id for item in route.outcomes}
    case_ids = {case.case_id for case in suite.cases}
    missing, unknown = case_ids - observed_cases, observed_cases - case_ids
    if missing or unknown:
        raise ValueError(
            f"Route {route.route_id} has missing cases {sorted(missing)} "
            f"and unknown cases {sorted(unknown)}."
        )
    if isinstance(route, NativeCompletionManifest):
        if route.route_id == _DETERMINISTIC_ID:
            raise ValueError("The extraction baseline has a reserved route ID.")
        completions = {item.case_id: item for item in route.outcomes}
        return {
            case.case_id: _bind_completion(case, completions[case.case_id], route.approval)
            for case in suite.cases
        }
    failures = {item.case_id: item for item in route.outcomes}
    return {
        case.case_id: _BoundNativeOutcome(
            answer=None,
            usage=QualificationUsage(
                model_attempts=failures[case.case_id].verify_packet(case.packet),
                prompt_tokens_reported=0,
                completion_tokens_reported=0,
                latency_attempts_reported=0,
                prompt_tokens=None,
                completion_tokens=None,
                latency_ms=None,
            ),
        )
        for case in suite.cases
    }


def _usage(receipt: DeskReceipt | None) -> QualificationUsage:
    attempts = receipt.attempts if receipt is not None else ()
    prompts = [item.prompt_tokens for item in attempts if item.prompt_tokens is not None]
    completions = [
        item.completion_tokens for item in attempts if item.completion_tokens is not None
    ]
    return QualificationUsage(
        model_attempts=len(attempts),
        prompt_tokens_reported=len(prompts),
        completion_tokens_reported=len(completions),
        latency_attempts_reported=len(attempts),
        prompt_tokens=sum(prompts) if prompts else None,
        completion_tokens=sum(completions) if completions else None,
        latency_ms=math.fsum(item.latency_ms for item in attempts) if attempts else None,
    )


def _score_case(
    case: QualificationCase, evidence: DeskReceipt | _BoundNativeOutcome | None
) -> QualificationCaseResult:
    receipt = evidence if isinstance(evidence, DeskReceipt) else None
    if isinstance(evidence, _BoundNativeOutcome):
        answer, usage = evidence.answer, evidence.usage
    else:
        answer = receipt.answer if receipt is not None else deterministic_extract(case.packet)
        verify_desk_answer(case.packet, answer)
        usage = _usage(receipt)
    findings = answer.findings if answer is not None else ()
    actual = {finding.text: finding.citations for finding in findings}
    reference = {finding.text for finding in case.reference.findings}
    missing_findings = tuple(
        item.text for item in case.reference.findings if item.text not in actual
    )
    missing_sources = tuple(
        dict.fromkeys(
            cite.source_id
            for finding in case.reference.findings
            for cite in finding.citations
            if not any(
                candidate.source_id == cite.source_id and cite.quote in candidate.quote
                for candidate in actual.get(finding.text, ())
            )
        )
    )
    unsupported = tuple(item.text for item in findings if item.text not in reference)
    outcome: Outcome
    if answer is None or (receipt is not None and receipt.status == "failed"):
        outcome = "operating_failure"
    elif answer.status == "abstained":
        outcome = (
            "valid_abstention" if case.reference.status == "abstained" else "unnecessary_abstention"
        )
    elif unsupported:
        outcome = "unsupported_assertion"
    elif missing_findings or missing_sources:
        outcome = "incomplete"
    else:
        outcome = "exact_match"
    return QualificationCaseResult(
        outcome=outcome,
        receipt_hash=evidence.receipt_hash if evidence is not None else None,
        missing_findings=missing_findings,
        missing_source_ids=missing_sources,
        unsupported_findings=unsupported,
        usage=usage,
    )


def _counts(results: Sequence[QualificationCaseResult]) -> QualificationCounts:
    counts = Counter(item.outcome for item in results)
    return QualificationCounts(
        case_count=len(results),
        correct_cases=counts["exact_match"] + counts["valid_abstention"],
        exact_matches=counts["exact_match"],
        incomplete=counts["incomplete"],
        unsupported_assertions=counts["unsupported_assertion"],
        unnecessary_abstentions=counts["unnecessary_abstention"],
        valid_abstentions=counts["valid_abstention"],
        operating_failures=counts["operating_failure"],
    )


def _route_totals(
    route: Route, pairs: tuple[QualificationPair, ...], side: Side
) -> QualificationRouteSummary:
    results = tuple(pair.left if side == "left" else pair.right for pair in pairs)
    recorded = tuple(item.usage for item in results)
    prompts = [item.prompt_tokens for item in recorded if item.prompt_tokens is not None]
    completions = [
        item.completion_tokens for item in recorded if item.completion_tokens is not None
    ]
    latencies = [item.latency_ms for item in recorded if item.latency_ms is not None]
    return QualificationRouteSummary(
        route_id=_DETERMINISTIC_ID if route == "deterministic" else route.route_id,
        manifest_hash=None if route == "deterministic" else route.content_hash,
        overall=_counts(results),
        clean=_counts(
            tuple(row for pair, row in zip(pairs, results, strict=True) if pair.context == "clean")
        ),
        contradictory=_counts(
            tuple(
                row
                for pair, row in zip(pairs, results, strict=True)
                if pair.context == "contradictory"
            )
        ),
        usage=QualificationUsage(
            model_attempts=sum(item.model_attempts for item in recorded),
            prompt_tokens_reported=sum(item.prompt_tokens_reported for item in recorded),
            completion_tokens_reported=sum(item.completion_tokens_reported for item in recorded),
            latency_attempts_reported=sum(item.latency_attempts_reported for item in recorded),
            prompt_tokens=sum(prompts) if prompts else None,
            completion_tokens=sum(completions) if completions else None,
            latency_ms=math.fsum(latencies) if latencies else None,
        ),
    )


def qualify_desk(suite: QualificationSuite, left: Route, right: Route) -> QualificationReport:
    """Score exactly paired frozen cases without making model requests."""
    suite = QualificationSuite.model_validate_json(suite.model_dump_json())
    left = (
        type(left).model_validate_json(left.model_dump_json()) if left != "deterministic" else left
    )
    right = (
        type(right).model_validate_json(right.model_dump_json())
        if right != "deterministic"
        else right
    )
    left_id = _DETERMINISTIC_ID if left == "deterministic" else left.route_id
    right_id = _DETERMINISTIC_ID if right == "deterministic" else right.route_id
    if left_id == right_id:
        raise ValueError("The comparison requires two distinct route identities.")
    lhs, rhs = _bind_route(suite, left), _bind_route(suite, right)
    if {item.receipt_hash for item in lhs.values() if item.receipt_hash is not None} & {
        item.receipt_hash for item in rhs.values() if item.receipt_hash is not None
    }:
        raise ValueError("The two routes must use independently captured receipts.")

    paired = []
    for case in suite.cases:
        first = _score_case(case, lhs.get(case.case_id))
        second = _score_case(case, rhs.get(case.case_id))
        difference = int(second.outcome in _CORRECT) - int(first.outcome in _CORRECT)
        change: Change = (
            "improved" if difference > 0 else "regressed" if difference < 0 else "unchanged"
        )
        paired.append(
            QualificationPair(
                case_id=case.case_id,
                case_hash=case.content_hash,
                context=case.context,
                reference_status=case.reference.status,
                left=first,
                right=second,
                change=change,
            )
        )
    pairs = tuple(paired)
    scope = {
        "synthetic": "synthetic_only",
        "archived": "operator_declared_archive",
        "user_provided": "user_provided",
    }[suite.dataset_kind]
    return build_hashed(
        QualificationReport,
        suite_id=suite.suite_id,
        suite_hash=suite.content_hash,
        dataset_kind=suite.dataset_kind,
        case_count=len(pairs),
        evidence_scope=scope,
        left=_route_totals(left, pairs, "left"),
        right=_route_totals(right, pairs, "right"),
        cases=pairs,
        improved=sum(pair.change == "improved" for pair in pairs),
        regressed=sum(pair.change == "regressed" for pair in pairs),
        unchanged=sum(pair.change == "unchanged" for pair in pairs),
    )


def _read_route(value: str, expected_sha256: str | None = None) -> Route:
    if value == "deterministic":
        if expected_sha256 is not None:
            raise ValueError("A manifest digest cannot be used with the deterministic baseline.")
        return "deterministic"
    data = Path(value).read_bytes()
    if expected_sha256 is not None and sha256(data).hexdigest() != expected_sha256:
        raise ValueError("Route manifest bytes do not match the expected SHA-256.")
    header = json.loads(data)
    if isinstance(header, dict):
        if header.get("schema_version") == NATIVE_FAILURE_SCHEMA:
            return NativeFailureManifest.model_validate_json(data)
        if header.get("schema_version") == NATIVE_COMPLETION_SCHEMA:
            if expected_sha256 is None:
                raise ValueError(
                    "A native completion route requires its approved manifest SHA-256."
                )
            check_native_json_members(data)
            return NativeCompletionManifest.model_validate_json(data)
    return QualificationManifest.model_validate_json(data)


def _read_native_trace(path: Path) -> bytes:
    with path.open("rb") as stream:
        return stream.read(MAX_NATIVE_TRACE_BYTES + 1)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    score = commands.add_parser("score", help="Score two paired routes offline")
    for side in ("left", "right"):
        score.add_argument(
            f"--{side}",
            required=True,
            help="Choose deterministic or a receipt or native manifest path",
        )
        score.add_argument(f"--{side}-sha256", help="Exact approved manifest digest for this route")
    native = commands.add_parser(
        "native-failures", help="Bind retained TradingAgents timeout traces"
    )
    native.add_argument("--trace", type=Path, action="append", required=True)
    completions = commands.add_parser(
        "native-completions", help="Bind independently approved TradingAgents completion traces"
    )
    completions.add_argument("--approval", type=Path, required=True)
    completions.add_argument("--trace", type=Path, action="append", required=True)
    packets = commands.add_parser("packets", help="Export runtime packets without case labels")
    inspect = commands.add_parser("inspect", help="Inspect operator-only labels and receipts")
    inspect.add_argument("--manifest", type=Path)
    for command in (score, packets, inspect):
        command.add_argument("--suite", type=Path, required=True)
    for command in (packets, inspect):
        command.add_argument("--case-id")
    args = parser.parse_args(argv)
    try:
        if args.command == "native-failures":
            traces = [_read_native_trace(path) for path in args.trace]
            print(canonical_json(build_tradingagents_failure_manifest(traces)))
            return
        if args.command == "native-completions":
            approval_bytes = args.approval.read_bytes()
            check_native_json_members(approval_bytes)
            approval = NativeCompletionApproval.model_validate_json(approval_bytes)
            traces = [_read_native_trace(path) for path in args.trace]
            print(canonical_json(build_tradingagents_completion_manifest(approval, traces)))
            return
        suite = QualificationSuite.model_validate_json(args.suite.read_bytes())
        if args.command == "score":
            print(
                canonical_json(
                    qualify_desk(
                        suite,
                        _read_route(args.left, args.left_sha256),
                        _read_route(args.right, args.right_sha256),
                    )
                )
            )
            return
        cases = tuple(case for case in suite.cases if args.case_id in (None, case.case_id))
        if not cases:
            raise ValueError("The requested case is not in the qualification suite.")
        if args.command == "packets":
            print(
                canonical_json([{"case_id": case.case_id, "packet": case.packet} for case in cases])
            )
            return
        manifest = (
            QualificationManifest.model_validate_json(args.manifest.read_bytes())
            if args.manifest is not None
            else None
        )
        receipts = _bind_receipts(suite, manifest) if manifest is not None else {}
        print(
            canonical_json(
                {
                    "suite_id": suite.suite_id,
                    "suite_hash": suite.content_hash,
                    "dataset_kind": suite.dataset_kind,
                    "cases": cases,
                    "route_id": manifest.route_id if manifest is not None else None,
                    "manifest_hash": manifest.content_hash if manifest is not None else None,
                    "outcomes": [
                        {"case_id": case.case_id, "receipt": receipts[case.case_id]}
                        for case in cases
                        if case.case_id in receipts
                    ],
                }
            )
        )
    except ValidationError:
        parser.exit(2, "Qualification suite or manifest failed schema or integrity checks.\n")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Desk qualification failed: {exc}\n")


if __name__ == "__main__":
    main()
