from dataclasses import dataclass

import pytest

from aegis.harness.model_router import ModelProviderError
from aegis.harness.writer_model import (
    WriterBudget,
    WriterModelResponse,
    WriterModelRouter,
)

METRICS = ("gross_margin", "inventory")
REQUEST = b'{"schema_version":"writer-presentation-v1","evidence":["src1"]}'


@dataclass
class _Provider:
    model_id: str = "test/model"
    model_revision: str = "v3"
    network_enabled: bool = False
    response: bytes = b'{"metric_order":["inventory","gross_margin"]}'
    tokens: int = 20
    calls: int = 0
    fail: bool = False

    def propose(self, request: bytes, budget: WriterBudget) -> WriterModelResponse:
        assert request.startswith(b"{")
        assert budget.max_output_tokens <= 384
        self.calls += 1
        if self.fail:
            raise ModelProviderError("private user data")
        return WriterModelResponse(payload=self.response, output_tokens=self.tokens)


def test_writer_uses_versioned_local_cache_and_denies_historical_reads() -> None:
    provider = _Provider()
    router = WriterModelRouter(provider)

    first = router.order_metrics(METRICS, REQUEST, mode="live_research")
    second = router.order_metrics(METRICS, REQUEST, mode="live_research")
    historical = router.order_metrics(METRICS, REQUEST, mode="historical")
    assert first.metric_order == ("inventory", "gross_margin")
    assert not first.cache_hit
    assert second.cache_hit
    assert second.request_hash == first.request_hash
    assert first.model_revision == "v3"
    assert historical.fallback == "historical_mode"
    assert historical.metric_order == METRICS
    assert not historical.cache_hit
    assert provider.calls == 1

    provider.model_revision = "v4"
    updated = router.order_metrics(METRICS, REQUEST, mode="live_research")
    assert updated.model_revision == "v4"
    assert updated.request_hash != first.request_hash
    assert provider.calls == 2


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b'{"metric_order":["gross_margin","inventory"],"inventory":999}', "invalid_output"),
        (b'{"metric_order":["gross_margin","gross_margin"]}', "invalid_output"),
        (b'{"metric_order":["unapproved","inventory"]}', "invalid_output"),
        (b"{}", "invalid_output"),
        (b" " * 2_000, "budget"),
    ],
)
def test_writer_falls_back_on_unsupported_output(payload: bytes, expected: str) -> None:
    provider = _Provider(response=payload)
    router = WriterModelRouter(provider)
    for _ in range(2):
        result = router.order_metrics(METRICS, REQUEST, mode="live_research")
        assert result.fallback == expected
        assert result.metric_order == METRICS
    assert provider.calls == 2


def test_writer_denies_value_flow_when_network_or_budget_disallows_provider() -> None:
    provider = _Provider(network_enabled=True)
    router = WriterModelRouter(provider, WriterBudget(max_input_bytes=10))
    assert router.order_metrics(METRICS, REQUEST, mode="live_research").fallback == "network_policy"
    provider.network_enabled = False
    assert router.order_metrics(METRICS, REQUEST, mode="live_research").fallback == "budget"
    assert provider.calls == 0

    result = WriterModelRouter(_Provider(fail=True)).order_metrics(
        METRICS, REQUEST, mode="live_research"
    )
    assert result.fallback == "provider_error"
    assert "private" not in result.model_dump_json()
