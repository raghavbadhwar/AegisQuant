"""Opt-in transport for one explicitly selected research model."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import os
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Annotated, Literal, cast
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from aegis.contracts import RunMode
from aegis.harness.model_router import ModelProviderError

if TYPE_CHECKING:
    import httpx

DeskProviderName = Literal["local", "nvidia", "openrouter"]
_NVIDIA_ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"
_OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
_DEFAULT_LOCAL_BASE = "http://127.0.0.1:11434/v1"
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,191}")
_OPENROUTER_FREE_ID = re.compile(r"[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*:free")
_API_KEY = re.compile(r"[!-~]{1,512}")
_MAX_INPUT_BYTES = 48_000
_MAX_RESPONSE_BYTES = 128_000
_MAX_OUTPUT_TOKENS = 4_096
_MAX_PROMPT_TOKENS = 16_384


class DeskModelProviderError(ModelProviderError):
    """A provider failure whose public code and message exclude request and response data."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class DeskModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    content: str = Field(min_length=1)
    provider: DeskProviderName
    requested_model: str = Field(min_length=1)
    actual_model: str = Field(min_length=1)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    response_id: str | None = None


class _Message(BaseModel):
    model_config = ConfigDict(strict=True)

    role: Literal["assistant"]
    content: str | None = None
    refusal: str | None = None
    tool_calls: list[object] | None = None


class _Choice(BaseModel):
    model_config = ConfigDict(strict=True)

    message: _Message
    finish_reason: str


class _Usage(BaseModel):
    model_config = ConfigDict(strict=True)

    prompt_tokens: int = Field(gt=0)
    completion_tokens: int = Field(gt=0)
    total_tokens: int = Field(gt=0)


class _Envelope(BaseModel):
    model_config = ConfigDict(strict=True)

    id: str | None = None
    model: str
    choices: list[_Choice] = Field(min_length=1, max_length=1)
    usage: _Usage


_ReportedCost = Annotated[int | Decimal, Field(ge=0)]


class _OpenRouterCostDetails(BaseModel):
    model_config = ConfigDict(strict=True)

    upstream_inference_cost: _ReportedCost | None = None
    upstream_inference_prompt_cost: _ReportedCost | None = None
    upstream_inference_completions_cost: _ReportedCost | None = None
    server_tool_cost: _ReportedCost | None = None


class _OpenRouterUsage(_Usage):
    cost: int | Decimal
    is_byok: bool = False
    cost_details: _OpenRouterCostDetails | None = None

    def check_free(self) -> None:
        details = self.cost_details
        reported = details.model_dump(exclude_unset=True) if details is not None else {}
        if self.cost != 0 or any(value not in (None, 0) for value in reported.values()):
            raise DeskModelProviderError(
                "nonzero_cost", "OpenRouter reported a nonzero cost for a free model request."
            )
        # A zero account charge does not account for a BYOK provider's own invoice.
        if self.is_byok and (
            reported.get("upstream_inference_cost") is None
            or any(value is None for value in reported.values())
        ):
            raise DeskModelProviderError(
                "invalid_response", "OpenRouter did not verify the upstream cost of the request."
            )


class _OpenRouterEnvelope(_Envelope):
    usage: _OpenRouterUsage


def _local_endpoint(value: str) -> str:
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
        if (
            not host
            or any(ord(character) <= 32 or ord(character) >= 127 for character in value)
            or parts.scheme not in {"http", "https"}
            or parts.username is not None
            or parts.password is not None
            or "?" in value
            or "#" in value
            or "%" in parts.netloc
            or parts.path not in {"", "/", "/v1", "/v1/"}
            or port == 0
        ):
            raise ValueError
        address = ipaddress.ip_address("127.0.0.1" if host == "localhost" else host)
        if not address.is_loopback:
            raise ValueError
    except ValueError:
        raise DeskModelProviderError(
            "invalid_configuration", "The local model base URL must use a loopback HTTP(S) /v1 URL."
        ) from None
    canonical_host = f"[{address}]" if address.version == 6 else str(address)
    netloc = f"{canonical_host}:{port}" if port is not None else canonical_host
    return urlunsplit((parts.scheme, netloc, "/v1/chat/completions", "", ""))


def _json_object(value: bytes | str, *, exact_numbers: bool = False) -> dict[str, object]:
    def object_from_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON key")
        return result

    def reject_constant(value: str) -> object:
        raise ValueError("non-finite JSON number")

    def finite_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("non-finite JSON number")
        return number

    def exact_decimal(value: str) -> Decimal:
        try:
            return Decimal(value)
        except InvalidOperation:
            raise ValueError("invalid JSON decimal") from None

    decoded: object = json.loads(
        value,
        object_pairs_hook=object_from_pairs,
        parse_constant=reject_constant,
        parse_float=exact_decimal if exact_numbers else finite_float,
    )
    if not isinstance(decoded, dict):
        raise ValueError("response is not a JSON object")
    return cast(dict[str, object], decoded)


def _require_live_research(mode: RunMode) -> None:
    if mode != "live_research":
        raise DeskModelProviderError(
            "mode_denied", "Model transport is available only in live research mode."
        )


class DeskModelProvider:
    """One OpenAI-compatible endpoint, with no redirects, model substitution, or fallback."""

    # Loopback transport also opens a socket, so it cannot enter replay or historical research.
    network_enabled = True

    def __init__(
        self,
        provider: DeskProviderName,
        model_id: str,
        *,
        expected_model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        expected_model = model_id if expected_model is None else expected_model
        if not _MODEL_ID.fullmatch(model_id) or not _MODEL_ID.fullmatch(expected_model):
            raise DeskModelProviderError(
                "invalid_configuration", "Set AEGIS_DESK_MODEL to an explicit model identifier."
            )
        if not 0 < timeout_seconds <= 30:
            raise DeskModelProviderError(
                "invalid_configuration", "The model timeout must be between 0 and 30 seconds."
            )
        if provider == "local":
            if api_key is not None:
                raise DeskModelProviderError(
                    "invalid_configuration", "Local model transport does not accept API keys."
                )
            self._endpoint = _local_endpoint(_DEFAULT_LOCAL_BASE if base_url is None else base_url)
        elif provider == "nvidia":
            if base_url is not None:
                raise DeskModelProviderError(
                    "invalid_configuration", "NVIDIA model transport uses its fixed HTTPS endpoint."
                )
            if api_key is None or not _API_KEY.fullmatch(api_key):
                raise DeskModelProviderError(
                    "missing_credential", "Set NVIDIA_API_KEY for the NVIDIA model provider."
                )
            self._endpoint = _NVIDIA_ENDPOINT
        elif provider == "openrouter":
            if base_url is not None:
                raise DeskModelProviderError(
                    "invalid_configuration", "OpenRouter uses its fixed HTTPS endpoint."
                )
            if (
                not _OPENROUTER_FREE_ID.fullmatch(model_id)
                or model_id.startswith("openrouter/")
                or expected_model != model_id
            ):
                raise DeskModelProviderError(
                    "invalid_configuration",
                    "Select a named OpenRouter owner/model:free variant and its exact identity.",
                )
            if api_key is None or not _API_KEY.fullmatch(api_key):
                raise DeskModelProviderError(
                    "missing_credential",
                    "Set OPENROUTER_API_KEY for the OpenRouter model provider.",
                )
            self._endpoint = _OPENROUTER_ENDPOINT
        else:
            raise DeskModelProviderError(
                "invalid_configuration", "Set AEGIS_DESK_PROVIDER to local, nvidia, or openrouter."
            )
        self.provider = provider
        self.model_id = model_id
        self.expected_model = expected_model
        self._api_key = SecretStr(api_key) if api_key is not None else None
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    def checkpoint_identity(self) -> dict[str, str | float]:
        """Identify request routing without reading or fingerprinting credentials."""
        return {
            "provider": self.provider,
            "endpoint": self._endpoint,
            "model": self.model_id,
            "expected_model": self.expected_model,
            "timeout_seconds": self._timeout_seconds,
        }

    def checkpoint_contains_credential(self, value: str) -> bool:
        if self._api_key is None:
            return False
        key = self._api_key.get_secret_value()
        return key in value or json.dumps(key, ensure_ascii=False)[1:-1] in value

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> DeskModelProvider:
        settings = os.environ if env is None else env
        provider = settings.get("AEGIS_DESK_PROVIDER")
        if provider not in {"local", "nvidia", "openrouter"}:
            raise DeskModelProviderError(
                "invalid_configuration", "Set AEGIS_DESK_PROVIDER to local, nvidia, or openrouter."
            )
        key_name = {"nvidia": "NVIDIA_API_KEY", "openrouter": "OPENROUTER_API_KEY"}.get(provider)
        return cls(
            cast(DeskProviderName, provider),
            settings.get("AEGIS_DESK_MODEL", ""),
            expected_model=settings.get("AEGIS_DESK_EXPECTED_MODEL"),
            base_url=settings.get("AEGIS_DESK_BASE_URL"),
            api_key=settings.get(key_name) if key_name is not None else None,
            transport=transport,
        )

    def complete(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int = 384,
        mode: RunMode = "live_research",
    ) -> DeskModelResponse:
        _require_live_research(mode)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise DeskModelProviderError(
                "async_call_required", "Use complete_async from an asynchronous research workflow."
            )
        return asyncio.run(
            self.complete_async(system=system, user=user, max_tokens=max_tokens, mode=mode)
        )

    async def complete_async(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int = 384,
        mode: RunMode = "live_research",
    ) -> DeskModelResponse:
        _require_live_research(mode)
        if type(max_tokens) is not int or not 1 <= max_tokens <= _MAX_OUTPUT_TOKENS:
            raise DeskModelProviderError("budget", "The requested output token limit is invalid.")
        if not isinstance(system, str) or not system.strip():
            raise DeskModelProviderError("invalid_request", "A system message is required.")
        if not isinstance(user, str) or not user.strip():
            raise DeskModelProviderError("invalid_request", "A user message is required.")
        if len(system) + len(user) > _MAX_INPUT_BYTES:
            raise DeskModelProviderError("budget", "The model request exceeds the body limit.")
        request = {
            "model": self.model_id,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        if self.provider == "openrouter":
            request["provider"] = {
                "allow_fallbacks": False,
                "require_parameters": True,
                "max_price": {"prompt": 0, "completion": 0, "request": 0},
            }
        try:
            payload = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()
        except UnicodeEncodeError:
            raise DeskModelProviderError(
                "invalid_request", "The model request contains invalid UTF-8 text."
            ) from None
        if len(payload) > _MAX_INPUT_BYTES:
            raise DeskModelProviderError("budget", "The model request exceeds the body limit.")
        body = await self._post(payload)
        return self._decode(body, max_tokens)

    async def _post(self, payload: bytes) -> bytes:
        try:
            import httpx
        except ImportError:
            raise DeskModelProviderError(
                "missing_dependency", "Install the sources extra to enable model transport."
            ) from None

        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "Content-Type": "application/json",
        }
        if self._api_key is not None:
            headers["Authorization"] = f"Bearer {self._api_key.get_secret_value()}"
        try:
            async with (
                asyncio.timeout(self._timeout_seconds),
                httpx.AsyncClient(
                    timeout=self._timeout_seconds,
                    follow_redirects=False,
                    trust_env=self.provider != "local",
                    transport=self._transport,
                ) as client,
                client.stream("POST", self._endpoint, headers=headers, content=payload) as response,
            ):
                if response.status_code != 200:
                    raise DeskModelProviderError(
                        "http_error", f"The model endpoint returned HTTP {response.status_code}."
                    )
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise DeskModelProviderError(
                        "invalid_response", "The model response used an unsupported encoding."
                    )
                body = bytearray()
                if response.is_stream_consumed:
                    # Custom transports may construct an already-buffered response.
                    if len(response.content) > _MAX_RESPONSE_BYTES:
                        raise DeskModelProviderError(
                            "budget", "The model response exceeds the body limit."
                        )
                    return response.content
                async for chunk in response.aiter_raw():
                    if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                        raise DeskModelProviderError(
                            "budget", "The model response exceeds the body limit."
                        )
                    body.extend(chunk)
                return bytes(body)
        except (TimeoutError, httpx.TimeoutException):
            raise DeskModelProviderError(
                "timeout", "The model request reached its time limit."
            ) from None
        except (httpx.HTTPError, OSError, ValueError):
            raise DeskModelProviderError(
                "transport_error", "The model endpoint could not be reached securely."
            ) from None

    def _decode(self, body: bytes, max_tokens: int) -> DeskModelResponse:
        try:
            openrouter = self.provider == "openrouter"
            envelope_type = _OpenRouterEnvelope if openrouter else _Envelope
            decoded = _json_object(body, exact_numbers=openrouter)
            if openrouter and decoded.get("error") is not None:
                raise ValueError("provider error in response envelope")
            envelope = envelope_type.model_validate(decoded)
        except (ValidationError, ValueError, RecursionError):
            raise DeskModelProviderError(
                "invalid_response", "The model response did not satisfy the response contract."
            ) from None
        if envelope.model != self.expected_model:
            raise DeskModelProviderError(
                "model_mismatch", "The endpoint reported an unexpected model identity."
            )
        if isinstance(envelope, _OpenRouterEnvelope):
            envelope.usage.check_free()
        usage = envelope.usage
        if usage.total_tokens != usage.prompt_tokens + usage.completion_tokens:
            raise DeskModelProviderError(
                "invalid_response", "The model token usage is inconsistent."
            )
        if usage.prompt_tokens > _MAX_PROMPT_TOKENS or usage.completion_tokens > max_tokens:
            raise DeskModelProviderError(
                "budget", "The model reported token usage above the budget."
            )
        choice = envelope.choices[0]
        if choice.finish_reason == "length":
            raise DeskModelProviderError("budget", "The model exhausted its output token budget.")
        if choice.finish_reason != "stop" or choice.message.tool_calls or choice.message.refusal:
            raise DeskModelProviderError(
                "invalid_response", "The model did not finish a JSON reply."
            )
        content = choice.message.content
        if content is None:
            raise DeskModelProviderError(
                "invalid_response", "The model response had no JSON object."
            )
        try:
            _json_object(content)
        except (ValueError, RecursionError):
            raise DeskModelProviderError(
                "invalid_json", "The model reply was not a valid JSON object."
            ) from None
        response_id = envelope.id
        if response_id is not None and not _MODEL_ID.fullmatch(response_id):
            response_id = None
        return DeskModelResponse(
            content=content,
            provider=self.provider,
            requested_model=self.model_id,
            actual_model=envelope.model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
            response_id=response_id,
        )
