"""Verified scoring input for the retained TradingAgents timeout traces only."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, model_validator

from aegis.contracts import canonical_sha256
from aegis.contracts.quant import FrozenContractModel, HashedContractModel, Sha256
from aegis.harness.desk_contracts import DeskPacket
from aegis.quant_research.hashing import build_hashed

NATIVE_FAILURE_SCHEMA = "aegis-tradingagents-failures-v1"
NATIVE_FAILURE_ROUTE = "tradingagents-native-v1.0.1"
MAX_NATIVE_TRACE_BYTES = 65_536
_REVISION = "121265d18d467ac717f7af99cb0d669c15d2e73c"
_ADAPTER_SHA256 = "0a0f2b31f6692e75f3a2e9ab397d6617aeef3140570bf6f8c35641438df1128a"
_MODEL = (
    "qwen3-4b-instruct-2507-q4_k_m@sha256:"
    "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"
)

# The four deployed exploratory cases and the earlier one-case margin probe.
_RETAINED_FAILURES = frozenset(
    {
        "f312447a6b3273186c42a0e4489150693fe2d1d01e987df4f7d54e96049a13ba",
        "f24d5bad79387889a8afb53117bf54cdee7966cecd37ed782238b7c8b0493559",
        "b0e431bfd71ca9d9ae6305923ce5e0fa7009c3f394b96e7ee1151734bb1236c7",
        "af2813c07d3731008bbe6b17501bea81ad4ea48f509ec4fccde2607a5ee0ea06",
        "4998769269ddedccc98ae311b31d2fa6f3cbac5e9c767477b5f9aa5fe575bd64",
    }
)


class _NativeProjection(FrozenContractModel):
    # Interpret selected fields only after verifying the exact retained bytes.
    model_config = ConfigDict(extra="ignore")


class _NativeSource(FrozenContractModel):
    source_id: str
    content_hash: Sha256


class _NativeCall(FrozenContractModel):
    request_sha256: Sha256
    model: str
    stream: Literal[True]


class _NativeUsage(FrozenContractModel):
    inputTokens: Literal[0]
    outputTokens: Literal[0]


class _NativeError(FrozenContractModel):
    kind: Literal["provider"]
    message: Literal["The operation was aborted due to timeout"]


class _NativeOutcome(_NativeProjection):
    status: Literal["failed"]
    answer: Literal[""]
    usage: _NativeUsage
    evidence: tuple[()]
    runs: tuple[()]
    error: _NativeError


class _NativeEvent(_NativeProjection):
    v: Literal[1]
    seq: int
    ts: str
    session: str
    turn: str
    event: dict[str, object]


class _NativeRun(_NativeProjection):
    case_id: str
    packet_sha256: Sha256
    model: str
    mode: Literal["loopback"]
    fixed_clock: str
    eligible: tuple[_NativeSource, ...]
    withheld_source_ids: tuple[str, ...]
    calls: tuple[_NativeCall]
    outcome: _NativeOutcome
    events: tuple[_NativeEvent, ...]


class _NativeTrace(FrozenContractModel):
    route: str
    revision: str
    runs: tuple[_NativeRun]


def _retained_run(raw: bytes, digest: str) -> _NativeRun:
    if (
        len(raw) > MAX_NATIVE_TRACE_BYTES
        or digest not in _RETAINED_FAILURES
        or sha256(raw).hexdigest() != digest
    ):
        raise ValueError("Expected exact bytes of a retained TradingAgents timeout trace.")
    trace = _NativeTrace.model_validate_json(raw)
    run = trace.runs[0]
    if (
        trace.route != NATIVE_FAILURE_ROUTE
        or trace.revision != _REVISION
        or run.model != _MODEL
        or any(call.model != run.model for call in run.calls)
    ):
        raise ValueError("Native trace does not match its pinned engine and requested model.")
    return run


class NativeFailureEvidence(FrozenContractModel):
    case_id: str
    trace_sha256: Sha256
    raw_trace: Annotated[str, Field(min_length=1, max_length=MAX_NATIVE_TRACE_BYTES)]

    @model_validator(mode="after")
    def verified_case_id(self) -> NativeFailureEvidence:
        run = self._run()
        if self.case_id != run.case_id:
            raise ValueError("Native trace case ID does not match its manifest entry.")
        return self

    def _run(self) -> _NativeRun:
        return _retained_run(self.raw_trace.encode("utf-8"), self.trace_sha256)

    def verify_packet(self, packet: DeskPacket) -> int:
        """Return submitted request count without inferring model execution or usage."""
        run = self._run()
        if (
            run.packet_sha256 != canonical_sha256(packet)
            or run.fixed_clock != packet.as_of.isoformat()
            or run.eligible
            != tuple(
                _NativeSource(source_id=source.source_id, content_hash=source.content_hash)
                for source in packet.eligible()
            )
            or run.withheld_source_ids
            != tuple(
                source.source_id for source in packet.evidence if source.available_at > packet.as_of
            )
        ):
            raise ValueError(
                "Native trace does not match the frozen packet, cutoff and eligible sources."
            )
        timestamp = (
            packet.as_of.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        )
        events = run.events
        kinds = tuple(item.event.get("type") for item in events)
        if (
            len(run.calls) != 1
            or len(events) < 5
            or kinds[:3] != ("session.started", "turn.started", "agent.started")
            or kinds[-2:] != ("agent.failed", "turn.failed")
            or any(kind != "model.text.delta" for kind in kinds[3:-2])
            or any(
                item.seq != index
                or item.ts != timestamp
                or item.session != events[0].session
                or item.turn != events[0].turn
                for index, item in enumerate(events)
            )
            or events[0].event.get("model") != run.model
            or events[0].event.get("version") != "1.0.1"
            or events[2].event.get("model") != run.model
            or events[-1].event.get("error") != run.outcome.error.model_dump()
        ):
            raise ValueError(
                "Native trace does not match its retained timeout and requested model."
            )
        return len(run.calls)


class NativeFailureManifest(HashedContractModel):
    schema_version: str = NATIVE_FAILURE_SCHEMA
    route_id: str = NATIVE_FAILURE_ROUTE
    adapter_sha256: Sha256 = _ADAPTER_SHA256
    revision: str = _REVISION
    outcomes: Annotated[tuple[NativeFailureEvidence, ...], Field(min_length=1, max_length=5)]

    @model_validator(mode="after")
    def unique_outcomes(self) -> NativeFailureManifest:
        if (
            self.schema_version != NATIVE_FAILURE_SCHEMA
            or self.route_id != NATIVE_FAILURE_ROUTE
            or self.adapter_sha256 != _ADAPTER_SHA256
            or self.revision != _REVISION
        ):
            raise ValueError(
                "Native failure manifest does not match its pinned schema and adapter."
            )
        if len({item.case_id for item in self.outcomes}) != len(self.outcomes):
            raise ValueError("A native failure manifest contains duplicate case IDs.")
        return self


def build_tradingagents_failure_manifest(traces: Sequence[bytes]) -> NativeFailureManifest:
    """Bind operator-supplied retained timeout traces without editing their bytes."""
    outcomes = []
    for raw in traces:
        digest = sha256(raw).hexdigest()
        run = _retained_run(raw, digest)
        outcomes.append(
            NativeFailureEvidence(
                case_id=run.case_id, trace_sha256=digest, raw_trace=raw.decode("utf-8")
            )
        )
    return build_hashed(NativeFailureManifest, outcomes=tuple(outcomes))
