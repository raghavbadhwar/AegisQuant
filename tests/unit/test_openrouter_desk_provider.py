"""Independent mock-HTTP acceptance for explicit free OpenRouter desk transport."""

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx
import pytest

from aegis.contracts import RunMode
from aegis.harness.desk_contracts import DeskEvidence, DeskPacket
from aegis.harness.desk_provider import DeskModelProvider, DeskModelProviderError
from aegis.harness.model_desk import run_configured_desk, verify_desk_receipt
from aegis.harness.network_guard import deny_network_io

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
ANALYST = "example/fixed-analyst:free"
REVIEWER = "example/fixed-reviewer:free"
SYSTEM = "Return a JSON object from the supplied evidence."
USER = "Public test input for the research desk."
KEY = "fixture-openrouter-key-not-a-real-credential"
TRACE = "private-test-reasoning-not-for-caller"
SETTINGS = {
    "AEGIS_DESK_PROVIDER": "openrouter",
    "AEGIS_DESK_MODEL": ANALYST,
    "OPENROUTER_API_KEY": KEY,
}
MISSING = object()


@pytest.fixture(autouse=True)
def _network_must_use_a_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    async def forbidden(*_args: object, **_kwargs: object) -> httpx.Response:
        pytest.fail("C20 acceptance must use the injected mock, not a network HTTP transport.")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


def _reply(
    request: httpx.Request,
    *,
    model: str = ANALYST,
    content: str = '{"claims":[]}',
    cost: object = 0,
) -> httpx.Response:
    usage: dict[str, object] = {"prompt_tokens": 20, "completion_tokens": 6, "total_tokens": 26}
    if cost is not MISSING:
        usage["cost"] = cost
    return httpx.Response(
        200,
        request=request,
        json={
            "id": "chatcmpl-openrouter-mock",
            "model": model,
            "choices": [
                {
                    "message": {"role": "assistant", "content": content, "reasoning": TRACE},
                    "finish_reason": "stop",
                }
            ],
            "usage": usage,
        },
    )


def _assert_safe_request(request: httpx.Request) -> dict[str, object]:
    assert request.method == "POST"
    assert str(request.url) == ENDPOINT
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert request.headers["Content-Type"] == "application/json"
    payload = json.loads(request.content)
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["stream"] is False
    assert "model" in payload and "models" not in payload
    assert "tools" not in payload and "tool_choice" not in payload
    preferences = payload["provider"]
    assert preferences["allow_fallbacks"] is False
    assert preferences["require_parameters"] is True
    prices = preferences["max_price"]
    assert prices == {"prompt": 0, "completion": 0, "request": 0}
    assert all(type(price) in (int, float) for price in prices.values())
    return payload


@pytest.mark.parametrize("cost", [0, 0.0])
def test_free_model_from_env_pins_https_identity_and_all_price_ceilings(cost: float) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = _assert_safe_request(request)
        assert payload["model"] == ANALYST
        assert payload["messages"] == [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": USER},
        ]
        assert payload["max_tokens"] == 16
        return _reply(request, cost=cost)

    provider = DeskModelProvider.from_env(
        SETTINGS | {"AEGIS_DESK_EXPECTED_MODEL": ANALYST}, transport=httpx.MockTransport(handler)
    )
    result = provider.complete(system=SYSTEM, user=USER, max_tokens=16)
    assert len(requests) == 1
    assert result.provider == "openrouter"
    assert result.requested_model == result.actual_model == ANALYST
    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens) == (20, 6, 26)
    assert result.content == '{"claims":[]}'
    assert TRACE not in result.model_dump_json()
    assert KEY not in result.model_dump_json()


def _unexpected_dispatch(_request: httpx.Request) -> httpx.Response:
    pytest.fail("OpenRouter configuration or replay denial must occur before dispatch.")


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        pytest.param(
            {"AEGIS_DESK_MODEL": "example/paid-alias"}, "invalid_configuration", id="paid"
        ),
        pytest.param({"AEGIS_DESK_MODEL": "openrouter/auto"}, "invalid_configuration", id="auto"),
        pytest.param({"AEGIS_DESK_MODEL": "openrouter/free"}, "invalid_configuration", id="router"),
        pytest.param(
            {"AEGIS_DESK_MODEL": "openrouter/auto:free"},
            "invalid_configuration",
            id="router-with-suffix",
        ),
        pytest.param(
            {"AEGIS_DESK_EXPECTED_MODEL": REVIEWER}, "invalid_configuration", id="unknown-expected"
        ),
        pytest.param(
            {"AEGIS_DESK_BASE_URL": "https://unapproved.example.invalid/api/v1"},
            "invalid_configuration",
            id="override",
        ),
        pytest.param({"OPENROUTER_API_KEY": ""}, "missing_credential", id="empty-key"),
        pytest.param({"OPENROUTER_API_KEY": "bad key"}, "missing_credential", id="invalid-key"),
        pytest.param({}, "missing_credential", id="missing-key"),
    ],
)
def test_invalid_or_unconfigured_transport_is_rejected_before_connecting(
    changes: dict[str, str],
    code: str,
) -> None:
    settings = SETTINGS | changes
    if not changes:
        del settings["OPENROUTER_API_KEY"]
    with pytest.raises(DeskModelProviderError) as error:
        DeskModelProvider.from_env(settings, transport=httpx.MockTransport(_unexpected_dispatch))
    assert error.value.code == code
    assert KEY not in str(error.value)


@pytest.mark.parametrize(
    ("model", "cost", "code"),
    [
        pytest.param("example/other:free", 0, "model_mismatch", id="other-model"),
        pytest.param(ANALYST.removesuffix(":free"), 0, "model_mismatch", id="paid-model-response"),
        pytest.param(ANALYST, 1e-9, "nonzero_cost", id="nonzero-cost"),
        pytest.param(ANALYST, MISSING, "invalid_response", id="missing-cost"),
        pytest.param(ANALYST, None, "invalid_response", id="null-cost"),
        pytest.param(ANALYST, "0", "invalid_response", id="string-cost"),
        pytest.param(ANALYST, False, "invalid_response", id="boolean-cost"),
    ],
)
def test_unverified_cost_or_model_is_explicit_failure(model: str, cost: object, code: str) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        _assert_safe_request(request)
        return _reply(request, model=model, cost=cost)

    provider = DeskModelProvider.from_env(SETTINGS, transport=httpx.MockTransport(handler))
    with pytest.raises(DeskModelProviderError) as failure:
        provider.complete(system=SYSTEM, user=USER)
    assert failure.value.code == code
    assert len(requests) == 1
    assert all(marker not in str(failure.value) for marker in (KEY, TRACE, USER))


def test_nonzero_json_cost_cannot_underflow_to_free() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        response = _reply(request, cost=0)
        raw = response.content
        assert b'"cost":0' in raw
        return httpx.Response(
            200, request=request, content=raw.replace(b'"cost":0', b'"cost":1e-999', 1)
        )

    provider = DeskModelProvider.from_env(SETTINGS, transport=httpx.MockTransport(handler))
    with pytest.raises(DeskModelProviderError, match=r"(?i)cost") as failure:
        provider.complete(system=SYSTEM, user=USER)
    assert failure.value.code == "nonzero_cost"


@pytest.mark.parametrize("status", [302, 400, 403, 429])
def test_http_rejection_is_redacted_and_never_redirected_or_retried(status: int) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(
            status,
            request=request,
            headers={"Location": "https://unapproved.example.invalid/redirect"},
            content=f"{USER} {TRACE} {KEY}".encode(),
        )

    provider = DeskModelProvider.from_env(SETTINGS, transport=httpx.MockTransport(handler))
    with pytest.raises(DeskModelProviderError, match=rf"HTTP {status}") as failure:
        provider.complete(system=SYSTEM, user=USER)
    assert failure.value.code == "http_error"
    assert requests == [ENDPOINT]
    assert all(marker not in str(failure.value) for marker in (KEY, TRACE, USER))


@pytest.mark.parametrize("mode", ["historical", "replay"])
def test_openrouter_requires_live_research_before_opening_any_socket(mode: RunMode) -> None:
    mock = httpx.MockTransport(_unexpected_dispatch)
    provider = DeskModelProvider.from_env(SETTINGS, transport=mock)
    with deny_network_io(), pytest.raises(DeskModelProviderError) as error:
        provider.complete(system=SYSTEM, user=USER, mode=mode)
    assert error.value.code == "mode_denied"


def _evidence_packet() -> DeskPacket:
    present = datetime(2025, 1, 1, tzinfo=UTC)
    rows = (
        ("eligible", "Quarter-end inventory was USD 25 million.", present),
        ("future", "Future-only inventory was USD 99 million.", present + timedelta(days=1)),
    )
    return DeskPacket(
        question="What was the reported quarter-end inventory?",
        as_of=present,
        dataset_kind="synthetic",
        evidence=tuple(
            DeskEvidence(
                source_id=identifier,
                text=text,
                available_at=at,
                content_hash=sha256(text.encode()).hexdigest(),
            )
            for identifier, text, at in rows
        ),
    )


def _configure_roles(
    monkeypatch: pytest.MonkeyPatch,
    transport: httpx.MockTransport,
    reviewer_model: str | None = REVIEWER,
) -> None:
    for variable in (
        "AEGIS_DESK_BASE_URL",
        "AEGIS_DESK_EXPECTED_MODEL",
        "AEGIS_DESK_POLICY_RELEASE",
        "AEGIS_DESK_RESPONSE_MODE",
        "AEGIS_DESK_REVIEWER_EXPECTED_MODEL",
        "AEGIS_DESK_REVIEWER_MODEL",
        "NVIDIA_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    for variable, value in SETTINGS.items():
        monkeypatch.setenv(variable, value)
    if reviewer_model is not None:
        monkeypatch.setenv("AEGIS_DESK_REVIEWER_MODEL", reviewer_model)
    original = DeskModelProvider.from_env

    def injected(
        _cls: type[DeskModelProvider], env: Mapping[str, str] | None = None
    ) -> DeskModelProvider:
        return original(env, transport=transport)

    monkeypatch.setattr(DeskModelProvider, "from_env", classmethod(injected))


def test_configured_analyst_and_reviewer_use_same_free_policy_only_with_eligible_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packet = _evidence_packet()
    quote = packet.evidence[0].text
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        outbound = _assert_safe_request(request)
        model = outbound["model"]
        calls.append(model)
        payload = json.loads(outbound["messages"][-1]["content"])
        assert payload["question"] == packet.question
        assert [item["source_id"] for item in payload["evidence"]] == ["eligible"]
        assert "Future-only" not in request.content.decode()
        output = (
            {"accepted": True, "reason": "The current-period quote directly supports the answer."}
            if "candidate" in payload
            else {
                "status": "answered",
                "reason": None,
                "findings": [
                    {"text": quote, "citations": [{"source_id": "eligible", "quote": quote}]}
                ],
            }
        )
        return _reply(request, model=model, content=json.dumps(output))

    _configure_roles(monkeypatch, httpx.MockTransport(handler))
    receipt = run_configured_desk(packet)
    verify_desk_receipt(receipt, packet)
    assert calls == [ANALYST, REVIEWER]
    assert receipt.status == "reviewed"
    assert receipt.eligible_source_ids == ("eligible",)
    assert receipt.withheld_source_ids == ("future",)
    assert tuple(attempt.provider for attempt in receipt.attempts) == ("openrouter", "openrouter")
    assert tuple(attempt.model for attempt in receipt.attempts) == (ANALYST, REVIEWER)
    assert KEY not in receipt.model_dump_json() and TRACE not in receipt.model_dump_json()


def test_paid_reviewer_aborts_before_running_the_free_analyst(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packet = _evidence_packet()
    _configure_roles(
        monkeypatch, httpx.MockTransport(_unexpected_dispatch), reviewer_model="example/paid"
    )
    receipt = run_configured_desk(packet)
    verify_desk_receipt(receipt, packet)
    assert receipt.status == "failed"
    assert receipt.error == "provider_configuration"
    assert receipt.attempts == ()


@pytest.mark.parametrize("transport_error", [True, False])
def test_failed_provider_request_is_recorded_without_sensitive_details(
    monkeypatch: pytest.MonkeyPatch,
    transport_error: bool,
) -> None:
    packet = _evidence_packet()
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        if transport_error:
            raise httpx.ProxyError(f"{KEY} {TRACE}", request=request)
        return httpx.Response(429, request=request, content=f"{KEY} {TRACE}".encode())

    _configure_roles(monkeypatch, httpx.MockTransport(handler), reviewer_model=None)
    receipt = run_configured_desk(packet)
    verify_desk_receipt(receipt, packet)
    assert receipt.status == "failed"
    assert receipt.error == "provider_error"
    assert len(receipt.attempts) == 1
    assert receipt.attempts[0].provider_code == (
        "transport_error" if transport_error else "http_error"
    )
    assert sent == [ENDPOINT]
    assert KEY not in receipt.model_dump_json() and TRACE not in receipt.model_dump_json()
