import asyncio
import json
from collections.abc import AsyncIterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from aegis.harness.desk_provider import DeskModelProvider, DeskModelProviderError
from aegis.harness.network_guard import deny_network_io

MODEL = "desk/selected-model"
SYSTEM = "Return a JSON object."
USER = "Use only this evidence."
KEY = "test-key-should-never-be-in-an-error"


def _reply(
    request: httpx.Request,
    *,
    model: str = MODEL,
    content: str = '{"claims":[]}',
    completion_tokens: int = 6,
    finish_reason: str = "stop",
) -> httpx.Response:
    return httpx.Response(
        200,
        request=request,
        json={
            "id": "chatcmpl-test",
            "model": model,
            "choices": [
                {
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": finish_reason,
                }
            ],
            "usage": {
                "prompt_tokens": 20,
                "completion_tokens": completion_tokens,
                "total_tokens": completion_tokens + 20,
            },
        },
    )


def test_local_json_transport_records_identity_usage_and_omits_api_key() -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert str(request.url) == "http://127.0.0.1:11434/v1/chat/completions"
        assert "Authorization" not in request.headers
        assert json.loads(request.content) == {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": USER},
            ],
            "max_tokens": 16,
            "response_format": {"type": "json_object"},
            "stream": False,
            "temperature": 0,
        }
        return _reply(request, model="desk/canonical-revision")

    provider = DeskModelProvider.from_env(
        {
            "AEGIS_DESK_PROVIDER": "local",
            "AEGIS_DESK_MODEL": MODEL,
            "AEGIS_DESK_EXPECTED_MODEL": "desk/canonical-revision",
            "AEGIS_DESK_BASE_URL": "http://localhost:11434/v1/",
            "NVIDIA_API_KEY": KEY,
        },
        transport=httpx.MockTransport(handle),
    )
    result = provider.complete(system=SYSTEM, user=USER, max_tokens=16)
    assert len(requests) == 1
    assert result.content == '{"claims":[]}'
    assert result.provider == "local"
    assert result.requested_model == MODEL
    assert result.actual_model == "desk/canonical-revision"
    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens) == (20, 6, 26)
    assert result.response_id == "chatcmpl-test"


def test_nvidia_key_is_sent_only_to_fixed_host_with_no_redirect_or_retry() -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert str(request.url) == "https://integrate.api.nvidia.com/v1/chat/completions"
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        return httpx.Response(
            302,
            headers={"Location": "https://example.invalid/redirect"},
            content=KEY.encode(),
            request=request,
        )

    provider = DeskModelProvider.from_env(
        {"AEGIS_DESK_PROVIDER": "nvidia", "AEGIS_DESK_MODEL": MODEL, "NVIDIA_API_KEY": KEY},
        transport=httpx.MockTransport(handle),
    )
    with pytest.raises(DeskModelProviderError, match="HTTP 302") as capture:
        provider.complete(system=SYSTEM, user=USER)
    assert capture.value.code == "http_error"
    assert len(requests) == 1
    assert KEY not in str(capture.value)


@pytest.mark.parametrize(
    "base_url",
    [
        "https://example.invalid/v1",
        "http://localhost.evil.test/v1",
        "http://127.0.0.1@example.invalid/v1",
        "http://name:secret@127.0.0.1/v1",
        "http://127.0.0.1/v1?key=secret",
        "http://127.0.0.1/v1#secret",
        "http://127.0.0.1/another-service",
        "http://127.0.0.1:0/v1",
        "http://[::]/v1",
    ],
)
def test_loopback_allowlist_rejects_unapproved_authority_or_path(base_url: str) -> None:
    with pytest.raises(DeskModelProviderError, match="loopback") as capture:
        DeskModelProvider("local", MODEL, base_url=base_url)
    assert capture.value.code == "invalid_configuration"
    assert base_url not in str(capture.value)


def test_configuration_requires_opt_in_model_and_hosted_credential() -> None:
    with pytest.raises(DeskModelProviderError, match="AEGIS_DESK_PROVIDER"):
        DeskModelProvider.from_env({})
    with pytest.raises(DeskModelProviderError, match="AEGIS_DESK_MODEL"):
        DeskModelProvider.from_env({"AEGIS_DESK_PROVIDER": "local"})
    with pytest.raises(DeskModelProviderError, match="NVIDIA_API_KEY"):
        DeskModelProvider.from_env({"AEGIS_DESK_PROVIDER": "nvidia", "AEGIS_DESK_MODEL": MODEL})
    with pytest.raises(DeskModelProviderError, match="fixed HTTPS"):
        DeskModelProvider("nvidia", MODEL, base_url="https://example.invalid", api_key=KEY)


@pytest.mark.parametrize(
    ("reply_values", "error_code"),
    [
        ({"model": "desk/unexpected"}, "model_mismatch"),
        ({"content": "[]"}, "invalid_json"),
        ({"content": f"raw provider output {KEY}"}, "invalid_json"),
        ({"content": '{"x":1,"x":2}'}, "invalid_json"),
        ({"content": '{"x":-1e999}'}, "invalid_json"),
        ({"finish_reason": "length"}, "budget"),
        ({"completion_tokens": 30}, "budget"),
        ({"completion_tokens": 0}, "invalid_response"),
    ],
)
def test_invalid_model_output_fails_explicitly_without_revealing_content(
    reply_values: dict[str, object], error_code: str
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        values = {
            "model": str(reply_values.get("model", MODEL)),
            "content": str(reply_values.get("content", '{"claims":[]}')),
            "finish_reason": str(reply_values.get("finish_reason", "stop")),
        }
        count = reply_values.get("completion_tokens", 6)
        assert isinstance(count, int)
        return _reply(request, completion_tokens=count, **values)

    provider = DeskModelProvider("local", MODEL, transport=httpx.MockTransport(handle))
    with pytest.raises(DeskModelProviderError) as capture:
        provider.complete(system=SYSTEM, user=USER, max_tokens=16)
    assert capture.value.code == error_code
    assert KEY not in str(capture.value)
    assert USER not in str(capture.value)


def test_historical_modes_and_oversized_requests_never_dispatch() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        pytest.fail("request should have been rejected before dispatch")

    provider = DeskModelProvider("local", MODEL, transport=httpx.MockTransport(handle))
    with deny_network_io(), pytest.raises(DeskModelProviderError, match="live research") as capture:
        provider.complete(system=SYSTEM, user=USER, mode="historical")
    assert capture.value.code == "mode_denied"
    with pytest.raises(DeskModelProviderError, match="body limit"):
        provider.complete(system=SYSTEM, user="é" * 25_000)
    with pytest.raises(DeskModelProviderError, match="output token limit"):
        provider.complete(system=SYSTEM, user=USER, max_tokens=8_192)


class _SlowResponse(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(0.01)
            yield b" "


class _LargeResponse(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(3):
            yield b" " * 50_000


@pytest.mark.parametrize(
    ("stream", "timeout_seconds", "error_code"),
    [(_SlowResponse, 0.04, "timeout"), (_LargeResponse, 1.0, "budget")],
)
def test_total_timeout_and_response_byte_limit_cover_streaming(
    stream: type[httpx.AsyncByteStream], timeout_seconds: float, error_code: str
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=stream(), request=request)

    provider = DeskModelProvider(
        "local", MODEL, timeout_seconds=timeout_seconds, transport=httpx.MockTransport(handle)
    )
    with pytest.raises(DeskModelProviderError) as capture:
        provider.complete(system=SYSTEM, user=USER)
    assert capture.value.code == error_code


@pytest.mark.requires_loopback
def test_loopback_transport_ignores_external_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[tuple[str, dict[str, object]]] = []
    body = _reply(httpx.Request("POST", "http://localhost")).content

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            size = int(self.headers["Content-Length"])
            received.append((self.path, json.loads(self.rfile.read(size))))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            transport = DeskModelProvider(
                "local", MODEL, base_url=f"http://localhost:{server.server_port}/v1"
            )
            response = transport.complete(system=SYSTEM, user=USER)
        finally:
            server.shutdown()
            thread.join()
    assert response.actual_model == MODEL
    assert len(received) == 1
    assert received[0][0] == "/v1/chat/completions"
    assert received[0][1]["model"] == MODEL
