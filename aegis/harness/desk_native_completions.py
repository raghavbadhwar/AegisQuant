"""Bind completed native TradingAgents traces to externally approved captures."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import (
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    field_validator,
    model_validator,
)

from aegis.contracts import canonical_sha256
from aegis.contracts.quant import FrozenContractModel, HashedContractModel, Sha256
from aegis.harness.desk_contracts import DeskAnswer, DeskPacket, verify_desk_answer
from aegis.harness.desk_native_qualification import MAX_NATIVE_TRACE_BYTES, NATIVE_FAILURE_ROUTE
from aegis.quant_research.hashing import build_hashed

NATIVE_COMPLETION_SCHEMA: Literal["aegis-tradingagents-completions-v1"] = (
    "aegis-tradingagents-completions-v1"
)
_Identifier = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"\S")]
_Tokens = Annotated[int, Field(ge=0)]
_Latency = Annotated[FiniteFloat, Field(ge=0)]


def _unique_members(items: list[tuple[str, object]]) -> dict[str, object]:
    members: dict[str, object] = {}
    for key, value in items:
        if key in members:
            raise ValueError("Native completion JSON contains duplicate object members.")
        members[key] = value
    return members


def check_native_json_members(raw: bytes | str) -> None:
    """Reject ambiguous objects before projecting preserved native JSON."""
    try:
        json.loads(raw, object_pairs_hook=_unique_members)
    except RecursionError as exc:
        raise ValueError("Native completion JSON is nested too deeply.") from exc


def _total_latency(attempts: Iterable[float]) -> float:
    try:
        return math.fsum(attempts)
    except OverflowError as exc:
        raise ValueError("Native completion latency total must be finite.") from exc


class NativeCompletionApproval(FrozenContractModel):
    """Operator-supplied trust input for an independently reviewed capture."""

    route_id: _Identifier
    reviewer_id: _Identifier
    revision: Literal["121265d18d467ac717f7af99cb0d669c15d2e73c"]
    adapter_sha256: Sha256
    expected_model: _Identifier
    trace_sha256: Annotated[tuple[Sha256, ...], Field(min_length=1)]

    @field_validator("trace_sha256", mode="before")
    @classmethod
    def freeze_trace_digests(cls, value: object) -> object:
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def check_unique_traces(self) -> NativeCompletionApproval:
        if len(set(self.trace_sha256)) != len(self.trace_sha256):
            raise ValueError("The approval contains duplicate native trace digests.")
        return self


class _Source(FrozenContractModel):
    source_id: _Identifier
    content_hash: Sha256


class _Call(FrozenContractModel):
    request_sha256: Sha256
    model: _Identifier
    stream: bool
    served_model: _Identifier
    prompt_tokens: _Tokens
    completion_tokens: _Tokens
    latency_ms: _Latency
    finish_reason: Literal["stop", "tool_calls", "length"] | None = None


class _NativeProjection(FrozenContractModel):
    # Native events and other recorded fields are preserved in the raw trace.
    model_config = ConfigDict(extra="ignore")


class _Usage(FrozenContractModel):
    # Preserve native counters such as reasoning usage when comparing records.
    model_config = ConfigDict(extra="allow")

    inputTokens: _Tokens
    outputTokens: _Tokens


class _Outcome(_NativeProjection):
    status: Literal["completed"]
    answer: str
    usage: _Usage
    error: object = None


class _Event(_NativeProjection):
    event: dict[str, object]


class _CompletedEvent(_NativeProjection):
    type: Literal["turn.completed"]
    answer: str
    usage: _Usage
    error: object = None


class _Run(_NativeProjection):
    case_id: _Identifier
    packet_sha256: Sha256
    model: _Identifier
    mode: Literal["loopback"]
    fixed_clock: str
    eligible: tuple[_Source, ...]
    withheld_source_ids: tuple[_Identifier, ...]
    calls: Annotated[tuple[_Call, ...], Field(min_length=1)]
    outcome: _Outcome
    events: tuple[_Event, ...] = ()

    @model_validator(mode="after")
    def check_completion(self) -> _Run:
        if self.outcome.error is not None:
            raise ValueError("A completed native outcome contains an error.")
        if "events" not in self.model_fields_set:
            return self
        if not self.events or any(
            entry.event.get("type") in ("turn.failed", "turn.completed")
            for entry in self.events[:-1]
        ):
            raise ValueError("Native events must terminate with one completed turn.")
        terminal = _CompletedEvent.model_validate(self.events[-1].event)
        if (
            terminal.error is not None
            or terminal.answer != self.outcome.answer
            or terminal.usage != self.outcome.usage
        ):
            raise ValueError("Native completed outcome does not reconcile with its terminal event.")
        return self


class _Trace(FrozenContractModel):
    route: str
    revision: str
    adapter_sha256: Sha256
    runs: tuple[_Run]


def _validate_trace(raw: bytes, digest: str, approval: NativeCompletionApproval) -> _Run:
    if not 0 < len(raw) <= MAX_NATIVE_TRACE_BYTES or sha256(raw).hexdigest() != digest:
        raise ValueError("Native completion trace bytes do not match their digest or size bound.")
    check_native_json_members(raw)
    trace = _Trace.model_validate_json(raw)
    run = trace.runs[0]
    if (
        trace.route != NATIVE_FAILURE_ROUTE
        or trace.revision != approval.revision
        or trace.adapter_sha256 != approval.adapter_sha256
        or run.model != approval.expected_model
        or any(
            not call.stream or call.model != run.model or call.served_model != run.model
            for call in run.calls
        )
    ):
        raise ValueError(
            "Native completion does not match the approved adapter and model identity."
        )
    # The approved relay records length responses but withholds them from the engine.
    accepted_calls = tuple(call for call in run.calls if call.finish_reason != "length")
    if not accepted_calls:
        raise ValueError("Native completion requires at least one engine-accepted response.")
    if (
        sum(call.prompt_tokens for call in accepted_calls) != run.outcome.usage.inputTokens
        or sum(call.completion_tokens for call in accepted_calls) != run.outcome.usage.outputTokens
    ):
        raise ValueError(
            "Native completion usage totals do not reconcile with engine-accepted calls."
        )
    return run


@dataclass(frozen=True)
class NativeCompletionResult:
    answer: DeskAnswer | None
    model_attempts: int
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float


class NativeCompletionEvidence(FrozenContractModel):
    case_id: _Identifier
    trace_sha256: Sha256
    raw_trace: Annotated[str, Field(min_length=1, max_length=MAX_NATIVE_TRACE_BYTES)]

    def _run(self, approval: NativeCompletionApproval) -> _Run:
        run = _validate_trace(self.raw_trace.encode("utf-8"), self.trace_sha256, approval)
        if run.case_id != self.case_id:
            raise ValueError("Native completion case ID does not match its manifest entry.")
        return run

    def verify_packet(
        self, packet: DeskPacket, approval: NativeCompletionApproval
    ) -> NativeCompletionResult:
        run = self._run(approval)
        eligible = tuple(
            _Source(source_id=source.source_id, content_hash=source.content_hash)
            for source in packet.eligible()
        )
        withheld = tuple(
            source.source_id for source in packet.evidence if source.available_at > packet.as_of
        )
        if (
            run.packet_sha256 != canonical_sha256(packet)
            or run.fixed_clock != packet.as_of.isoformat()
            or run.eligible != eligible
            or run.withheld_source_ids != withheld
        ):
            raise ValueError(
                "Native completion does not match the frozen packet, cutoff and eligible sources."
            )
        try:
            check_native_json_members(run.outcome.answer)
            answer = DeskAnswer.model_validate_json(run.outcome.answer)
        except ValueError:
            answer = None
        if answer is not None:
            verify_desk_answer(packet, answer)
        return NativeCompletionResult(
            answer=answer,
            model_attempts=len(run.calls),
            prompt_tokens=sum(call.prompt_tokens for call in run.calls),
            completion_tokens=sum(call.completion_tokens for call in run.calls),
            latency_ms=_total_latency(call.latency_ms for call in run.calls),
        )


class NativeCompletionManifest(HashedContractModel):
    schema_version: Literal["aegis-tradingagents-completions-v1"] = NATIVE_COMPLETION_SCHEMA
    approval: NativeCompletionApproval
    outcomes: Annotated[tuple[NativeCompletionEvidence, ...], Field(min_length=1)]

    @property
    def route_id(self) -> str:
        return self.approval.route_id

    @model_validator(mode="after")
    def check_approval(self) -> NativeCompletionManifest:
        digests = {item.trace_sha256 for item in self.outcomes}
        if (
            len(digests) != len(self.outcomes)
            or digests != set(self.approval.trace_sha256)
            or len({item.case_id for item in self.outcomes}) != len(self.outcomes)
        ):
            raise ValueError("Native completion manifest must match the unique approved captures.")
        _total_latency(
            _total_latency(call.latency_ms for call in item._run(self.approval).calls)
            for item in self.outcomes
        )
        return self


def build_tradingagents_completion_manifest(
    approval: NativeCompletionApproval, traces: Sequence[bytes]
) -> NativeCompletionManifest:
    """Bind only approved raw trace bytes, retaining the independent review record."""
    approval = NativeCompletionApproval.model_validate_json(approval.model_dump_json())
    outcomes = []
    approved = set(approval.trace_sha256)
    for raw in traces:
        digest = sha256(raw).hexdigest()
        if digest not in approved:
            raise ValueError("Native completion trace is absent from the independent approval.")
        run = _validate_trace(raw, digest, approval)
        outcomes.append(
            NativeCompletionEvidence(
                case_id=run.case_id, trace_sha256=digest, raw_trace=raw.decode("utf-8")
            )
        )
    return build_hashed(NativeCompletionManifest, approval=approval, outcomes=tuple(outcomes))
