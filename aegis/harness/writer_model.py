"""Bounded optional local model routing for research-draft presentation."""

from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aegis.contracts import canonical_sha256
from aegis.harness.model_router import ModelProviderError

_SCHEMA_VERSION = "writer-presentation-v1"


class WriterBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    max_input_bytes: int = Field(default=6_000, gt=0, le=24_000)
    max_output_bytes: int = Field(default=1_536, gt=0, le=4_096)
    max_output_tokens: int = Field(default=384, gt=0, le=384)
    timeout_seconds: float = Field(default=15.0, gt=0, le=15.0)


class WriterModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    payload: bytes
    output_tokens: int = Field(ge=0)


class LocalWriterProvider(Protocol):
    """Trusted adapter to a local, network-isolated runtime with a pinned artifact.

    The adapter must honor the supplied generation and cancellation limits. Historical
    and replay calls never invoke an adapter or read its cache.
    """

    model_id: str
    model_revision: str
    network_enabled: bool

    def propose(self, request: bytes, budget: WriterBudget) -> WriterModelResponse: ...


class _Presentation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    metric_order: tuple[str, ...]


WriterFallback = Literal[
    "historical_mode", "network_policy", "budget", "provider_error", "invalid_output"
]


class WriterModelDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    request_hash: str
    metric_order: tuple[str, ...]
    model_id: str | None = None
    model_revision: str | None = None
    fallback: WriterFallback | None = None
    cache_hit: bool = False


class WriterModelRouter:
    """A model can order the complete, supported metric set; only code renders claims."""

    def __init__(
        self,
        provider: LocalWriterProvider,
        budget: WriterBudget | None = None,
        cache_size: int = 32,
    ) -> None:
        if not 0 <= cache_size <= 128:
            raise ValueError("writer cache size must be between 0 and 128")
        if not provider.model_id.strip() or not provider.model_revision.strip():
            raise ValueError("writer provider requires a pinned model identifier and revision")
        self._provider = provider
        self._budget = budget or WriterBudget()
        self._cache_size = cache_size
        self._cache: OrderedDict[str, WriterModelDecision] = OrderedDict()
        self._lock = Lock()

    def order_metrics(
        self,
        metric_names: tuple[str, ...],
        evidence_summary: bytes,
        *,
        mode: Literal["historical", "replay", "live_research"],
    ) -> WriterModelDecision:
        provider = self._provider
        request_hash = canonical_sha256(
            {
                "schema": _SCHEMA_VERSION,
                "model_id": provider.model_id,
                "revision": provider.model_revision,
                "metric_names": metric_names,
                "request": sha256(evidence_summary).hexdigest(),
                "budget": self._budget,
            }
        )

        def fallback(reason: WriterFallback) -> WriterModelDecision:
            return WriterModelDecision(
                request_hash=request_hash, metric_order=metric_names, fallback=reason
            )

        if mode != "live_research":
            return fallback("historical_mode")
        if provider.network_enabled:
            return fallback("network_policy")
        if len(evidence_summary) > self._budget.max_input_bytes:
            return fallback("budget")

        with self._lock:
            if request_hash in self._cache:
                self._cache.move_to_end(request_hash)
                return self._cache[request_hash].model_copy(update={"cache_hit": True})

            started = monotonic()
            try:
                response = provider.propose(evidence_summary, self._budget)
            except TimeoutError:
                return fallback("budget")
            except ModelProviderError:
                return fallback("provider_error")
            if (
                not isinstance(response, WriterModelResponse)
                or response.output_tokens < 0
                or response.output_tokens > self._budget.max_output_tokens
                or len(response.payload) > self._budget.max_output_bytes
                or monotonic() - started > self._budget.timeout_seconds
            ):
                return fallback("budget")
            try:
                presentation = _Presentation.model_validate_json(response.payload)
            except ValidationError:
                return fallback("invalid_output")
            order = presentation.metric_order
            if len(order) != len(metric_names) or set(order) != set(metric_names):
                return fallback("invalid_output")
            decision = WriterModelDecision(
                request_hash=request_hash,
                metric_order=order,
                model_id=provider.model_id,
                model_revision=provider.model_revision,
            )
            if self._cache_size:
                self._cache[request_hash] = decision
                if len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
            return decision
