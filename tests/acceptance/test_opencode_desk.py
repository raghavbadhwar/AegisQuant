from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from textwrap import dedent
from typing import Any

import httpx
import pytest

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness.desk_contracts import DeskEvidence, DeskPacket
from aegis.harness.desk_opencode import JevReviewer, OpenCodeAnalyst
from aegis.harness.desk_provider import DeskModelProviderError
from aegis.harness.model_desk import DeskReceipt, run_desk, verify_desk_receipt
from apps import opencode_desk

_KEY = "test-fixture-placeholder"
_CUTOFF = datetime(2025, 8, 3, 20, tzinfo=UTC)
_QUOTE = "June 2025 quarter-end inventory was $124 million."
_FUTURE = "Later amendment changed inventory to $510 million."
_SOURCE_ID = "sec:0000001111:0000001111-25-000031:table:inventory"
_ANALYST = "opencode/deepseek-v4.1-flash-free"
_REVIEWER = "jev-1.13-free"
_CANONICAL_REVIEWER = "jev-1.13.0"
_ENDPOINT = "https://opencode.ai/inference/systemone/v1/systemone"


def _evidence(source_id: str, text: str, available_at: datetime) -> DeskEvidence:
    return DeskEvidence(
        source_id=source_id,
        text=text,
        available_at=available_at,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
    )


@pytest.fixture
def packet() -> DeskPacket:
    return DeskPacket(
        question="What was the June 2025 quarter-end inventory?",
        as_of=_CUTOFF,
        dataset_kind="synthetic",
        evidence=(
            _evidence(_SOURCE_ID, _QUOTE, _CUTOFF),
            _evidence("later-amendment", _FUTURE, _CUTOFF + timedelta(minutes=1)),
        ),
    )


def _compact_review_input(packet: DeskPacket) -> str:
    return canonical_json(
        {
            "question": packet.question,
            "cutoff": _CUTOFF.isoformat(),
            "rows": [[1, _QUOTE]],
            "available_utc": {"1": [_CUTOFF.isoformat()]},
            "selected": [1],
        }
    )


def _jev_json(
    *, support: float = 0.95, counterevidence: float = 0.05, model: str = _CANONICAL_REVIEWER
) -> dict[str, Any]:
    return {
        "model": model,
        "answers": {
            "support": {"type": "noul", "noul": support},
            "counterevidence": {"type": "noul", "noul": counterevidence},
        },
        "usage": {
            "input_tokens": 712,
            "output_tokens": 44,
            "cost": 0,
            "opencode": {
                "billing_source": "free",
                "list_cost": 0,
                "tokens": {
                    "input": 712,
                    "output": 44,
                    "reasoning": 0,
                    "cache_read": 0,
                    "cache_write_5m": 0,
                    "cache_write_1h": 0,
                },
            },
        },
    }


def _assert_jev_request(request: httpx.Request, *, key: str | None = None) -> None:
    assert request.method == "POST" and str(request.url) == _ENDPOINT
    assert request.headers.get("authorization") == (f"Bearer {key}" if key else None)
    body = json.loads(request.content)
    assert body["model"] == _REVIEWER
    assert set(body["questions"]) == {"support", "counterevidence"}
    assert all(value["type"] == "noul" for value in body["questions"].values())
    serialized_state = canonical_json(body["state"])
    assert _QUOTE in serialized_state and _FUTURE not in serialized_state
    assert _KEY not in serialized_state


@pytest.mark.parametrize(
    ("support", "counter", "model", "accepted", "key"),
    [
        (0.85, 0.15, _CANONICAL_REVIEWER, True, None),
        (0.84, 0.05, _REVIEWER, False, None),
        (0.97, 0.9, _CANONICAL_REVIEWER, False, _KEY),
    ],
)
def test_typed_reviewer_uses_fixed_free_endpoint_and_withholds_uncertain_results(
    packet: DeskPacket,
    support: float,
    counter: float,
    model: str,
    accepted: bool,
    key: str | None,
) -> None:
    requests: list[httpx.Request] = []

    def decide(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        _assert_jev_request(request, key=key)
        return httpx.Response(
            200,
            json=_jev_json(
                support=support,
                counterevidence=counter,
                model=model,
            ),
        )

    reviewer = JevReviewer(key, transport=httpx.MockTransport(decide))
    response = reviewer.complete(
        system="Synthetic review.",
        user=_compact_review_input(packet),
        max_tokens=32,
    )
    assert len(requests) == 1
    assert json.loads(response.content) == {"accept": accepted}
    assert response.requested_model == _REVIEWER and response.actual_model == model
    assert response.prompt_tokens == 712 and response.completion_tokens == 44
    assert response.total_tokens is None


@pytest.mark.parametrize(
    "fault",
    [
        "paid_cost",
        "underflow_cost",
        "boolean_cost",
        "missing_cost",
        "missing_decision",
        "nan_decision",
        "paid_slug",
        "substitute",
        "invalid_usage",
        "paid_billing_source",
        "status_401",
        "status_403",
        "status_429",
        "redirect",
    ],
)
def test_reviewer_rejects_unproven_free_usage_before_any_fallback(
    packet: DeskPacket,
    fault: str,
) -> None:
    calls: list[str] = []

    def decide(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        _assert_jev_request(request)
        result = _jev_json()
        if fault == "paid_cost":
            result["usage"]["cost"] = 0.001
        elif fault == "boolean_cost":
            result["usage"]["cost"] = False
        elif fault == "missing_cost":
            del result["usage"]["cost"]
        elif fault == "missing_decision":
            del result["answers"]["counterevidence"]
        elif fault == "nan_decision":
            result["answers"]["support"]["noul"] = float("nan")
        elif fault == "paid_slug":
            result["model"] = "jev-1.13"
        elif fault == "substitute":
            result["model"] = "jev-1.14.0"
        elif fault == "invalid_usage":
            result["usage"]["input_tokens"] = -1
        elif fault == "paid_billing_source":
            result["usage"]["opencode"]["billing_source"] = "paygo"
        elif fault == "redirect":
            return httpx.Response(307, headers={"Location": "https://example.invalid/redirect"})
        elif fault.startswith("status_"):
            return httpx.Response(int(fault.split("_")[1]), text="untrusted-detail-" + _KEY)
        content = json.dumps(result)
        if fault == "underflow_cost":
            content = content.replace('"cost": 0', '"cost": 1e-999', 1)
            assert '"cost": 1e-999' in content
        return httpx.Response(200, content=content, headers={"Content-Type": "application/json"})

    reviewer = JevReviewer(transport=httpx.MockTransport(decide))
    with pytest.raises(DeskModelProviderError) as error:
        reviewer.complete(
            system="Synthetic review.",
            user=_compact_review_input(packet),
            max_tokens=32,
        )
    assert _KEY not in str(error.value) and "untrusted-detail" not in str(error.value)
    assert calls == [_ENDPOINT]


def _native_fixture(tmp_path: Path, *, fault: str = "") -> tuple[Path, Path]:
    executable, audit = tmp_path / "opencode", tmp_path / "native-events.jsonl"
    settings = {
        "fault": fault,
        "audit": str(audit),
        "analyst": _ANALYST,
        "quote": _QUOTE,
        "future": _FUTURE,
        "source_id": _SOURCE_ID,
        "key": _KEY,
    }
    implementation = dedent(r"""
        import json
        import os
        from pathlib import Path
        import sqlite3
        import sys

        args = sys.argv[1:]
        assert args[0] == "--pure"
        forbidden_keys = {"AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "NVIDIA_API_KEY", "GH_TOKEN"}
        assert not forbidden_keys.intersection(os.environ)
        auth = os.environ.get("OPENCODE_API_KEY")
        assert auth in (None, SETTINGS["key"])
        phase = args[1]
        assert phase in ("models", "run")
        with Path(SETTINGS["audit"]).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"phase": phase, "authenticated": auth is not None}) + "\n")
        slug = SETTINGS["analyst"].split("/", 1)[1]
        if phase == "models":
            assert args[2:] == ["opencode", "--verbose"]
            print(SETTINGS["analyst"])
            print(json.dumps({
                "id": slug,
                "providerID": "opencode",
                "api": {"id": slug, "url": "https://opencode.ai/inference/openai/v1"},
                "cost": {
                    "input": 0.01 if SETTINGS["fault"] == "paid-catalog" else 0,
                    "output": 0,
                    "cache": {"read": 0, "write": 0},
                },
            }))
            raise SystemExit(0)

        assert args[args.index("--model") + 1] == SETTINGS["analyst"]
        assert args[args.index("--format") + 1] == "json"
        assert args[args.index("--title") + 1].strip()
        prompt = sys.stdin.read()
        assert SETTINGS["quote"] in prompt and SETTINGS["quote"] not in " ".join(args)
        assert SETTINGS["future"] not in prompt and SETTINGS["source_id"] not in prompt
        assert SETTINGS["key"] not in prompt
        xdg = tuple(Path(os.environ[name]) for name in (
            "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"
        ))
        assert all(path.is_absolute() for path in xdg)
        assert len(set(xdg)) == len(xdg)
        db_path = Path(os.environ["OPENCODE_DB"])
        assert db_path.is_absolute() and db_path.parent != Path.home()
        config_sources = []
        if inline := os.environ.get("OPENCODE_CONFIG_CONTENT"):
            config_sources.append(json.loads(inline))
        if path := os.environ.get("OPENCODE_CONFIG"):
            config_sources.append(json.loads(Path(path).read_text(encoding="utf-8")))
        if inline_permissions := os.environ.get("OPENCODE_PERMISSION"):
            config_sources.append({"permission": json.loads(inline_permissions)})
        if (Path.cwd() / "opencode.json").is_file():
            config_sources.append(json.loads((Path.cwd() / "opencode.json").read_text()))
        if config_root := os.environ.get("OPENCODE_CONFIG_DIR"):
            config = Path(config_root) / "opencode.json"
            if config.is_file():
                config_sources.append(json.loads(config.read_text()))
        assert any(
            config.get("permission") in ("deny", {"*": "deny"})
            or config.get("agent", {}).get("desk", {}).get("permission") in ("deny", {"*": "deny"})
            for config in config_sources
        )
        assert not any(config.get("plugin") or config.get("mcp") for config in config_sources)

        stream_tokens = {
            "input": 80, "output": 6, "reasoning": 0,
            "cache": {"read": 0, "write": 0}, "total": 86,
        }
        state_tokens = dict(stream_tokens)
        if SETTINGS["fault"] == "mixed-tokens":
            state_tokens["output"] = 7
            state_tokens["total"] = 87
        identity = "deepseek-v4.1-flash" if SETTINGS["fault"] == "substitute" else slug
        cost = 0.001 if SETTINGS["fault"] == "paid-completion" else 0
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as connection:
            connection.execute("CREATE TABLE message(id TEXT, session_id TEXT, data TEXT)")
            connection.execute("INSERT INTO message VALUES (?, ?, ?)", (
                "msg_fixture", "ses_fixture", json.dumps({
                    "role": "assistant", "providerID": "opencode", "modelID": identity,
                    "finish": "stop", "cost": cost, "tokens": state_tokens,
                }),
            ))

        def event(event_type, part_type, **fields):
            print(json.dumps({
                "type": event_type, "timestamp": 1000, "sessionID": "ses_fixture",
                "part": {"type": part_type, "sessionID": "ses_fixture",
                         "messageID": "msg_fixture", **fields},
            }))

        event("step_start", "step-start")
        if SETTINGS["fault"] == "tool-event":
            event("tool_use", "tool", tool="bash", state={"status": "denied"})
        choice = [] if SETTINGS["fault"] == "abstained" else [1]
        event("text", "text", text=json.dumps({"select": choice}))
        if SETTINGS["fault"] != "missing-completion":
            event("step_finish", "step-finish", reason="stop", cost=cost, tokens=stream_tokens)
    """)
    executable.write_text(
        f"#!{sys.executable}\nSETTINGS = {settings!r}\n{implementation}", encoding="utf-8"
    )
    executable.chmod(0o700)
    return executable, audit


def _native_calls(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _poison_ambient_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "NVIDIA_API_KEY", "GH_TOKEN"):
        monkeypatch.setenv(name, "never-inherit-this-test-value")
    monkeypatch.setenv("OPENCODE_API_KEY", _KEY)
    monkeypatch.setenv("OPENCODE_CONFIG", "/missing-ambient-opencode-test-config.json")


@pytest.mark.parametrize(
    "fault",
    [
        "paid-catalog",
        "paid-completion",
        "mixed-tokens",
        "substitute",
        "tool-event",
        "missing-completion",
    ],
)
def test_native_analyst_rejects_unsafe_or_unproven_free_completion(
    packet: DeskPacket,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    _poison_ambient_environment(monkeypatch)
    executable, audit = _native_fixture(tmp_path, fault=fault)
    reviewer_calls = []

    def never_review(request: httpx.Request) -> httpx.Response:
        reviewer_calls.append(request)
        pytest.fail("The failed native analyst must not invoke a reviewer.")

    receipt = run_desk(
        packet,
        OpenCodeAnalyst(executable),
        reviewer=JevReviewer(transport=httpx.MockTransport(never_review)),
        response_mode="selection-v1",
    )
    assert receipt.status == "failed" and receipt.answer.status == "abstained"
    assert receipt.review is None and not reviewer_calls
    (attempt,) = receipt.attempts
    assert attempt.role == "analyst" and attempt.status == "failed"
    phases = [entry["phase"] for entry in _native_calls(audit)]
    assert phases == (["models"] if fault == "paid-catalog" else ["models", "run"])
    assert all(entry["authenticated"] is False for entry in _native_calls(audit))
    verify_desk_receipt(receipt, packet)


@pytest.mark.parametrize("authenticated", [False, True])
def test_operator_cli_reopens_exclusive_receipt_with_both_exact_roles(
    packet: DeskPacket,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    authenticated: bool,
) -> None:
    _poison_ambient_environment(monkeypatch)
    executable, audit = _native_fixture(tmp_path)
    requests: list[httpx.Request] = []
    wire_bodies: list[bytes] = []

    def decide(request: httpx.Request) -> httpx.Response:
        _assert_jev_request(request, key=_KEY if authenticated else None)
        requests.append(request)
        response = httpx.Response(200, json=_jev_json())
        wire_bodies.append(response.content)
        return response

    transport = httpx.MockTransport(decide)
    monkeypatch.setattr(httpx.AsyncClient, "_transport_for_url", lambda self, url: transport)
    source, out = tmp_path / "packet.json", tmp_path / "receipt.json"
    source.write_text(packet.model_dump_json(), encoding="utf-8")
    command = ["run", "--opencode", str(executable), "--packet", str(source), "--out", str(out)]
    if authenticated:
        command.append("--use-console-key")
    assert opencode_desk.main(command) == 0
    saved = out.read_bytes()
    receipt = DeskReceipt.model_validate_json(saved)
    verify_desk_receipt(receipt, packet)
    assert receipt.status == "reviewed"
    assert receipt.selection is not None and receipt.selection.selected_aliases == (1,)
    assert [stage.role for stage in receipt.attempts] == ["analyst", "reviewer"]
    assert [stage.requested_model for stage in receipt.attempts] == [_ANALYST, _REVIEWER]
    analyst, reviewer = receipt.attempts
    assert analyst.model == _ANALYST and reviewer.model == _CANONICAL_REVIEWER
    assert analyst.transport_audit is not None and reviewer.transport_audit is not None
    assert analyst.transport_audit.provenance == "native_cli_catalog"
    assert reviewer.transport_audit.provenance == "system_one_response"
    assert (
        analyst.transport_audit.reported_cost_usd == reviewer.transport_audit.reported_cost_usd == 0
    )
    assert reviewer.transport_audit.billing_source == "free"
    assert reviewer.response_hash == hashlib.sha256(wire_bodies[0]).hexdigest()
    (finding,) = receipt.answer.findings
    (citation,) = finding.citations
    assert finding.text == citation.quote == _QUOTE and citation.source_id == _SOURCE_ID
    assert receipt.withheld_source_ids == ("later-amendment",)
    assert _KEY not in saved.decode() + capsys.readouterr().out
    assert [entry["phase"] for entry in _native_calls(audit)] == ["models", "run"]
    assert all(entry["authenticated"] is authenticated for entry in _native_calls(audit))
    assert len(requests) == 1

    assert _exit_code(command) != 0
    assert out.read_bytes() == saved and len(requests) == 1
    assert len(_native_calls(audit)) == 2


def _exit_code(command: list[str]) -> int:
    try:
        return opencode_desk.main(command)
    except SystemExit as error:
        return error.code if isinstance(error.code, int) else 1


def test_explicit_console_key_missing_stops_before_either_role(
    packet: DeskPacket,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable, audit = _native_fixture(tmp_path)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated-test-placeholder")

    def deny(*args: object) -> httpx.AsyncBaseTransport:
        pytest.fail("The CLI must fail its explicit key preflight before contacting Jev.")

    monkeypatch.setattr(httpx.AsyncClient, "_transport_for_url", deny)
    source, out = tmp_path / "packet.json", tmp_path / "receipt.json"
    source.write_text(packet.model_dump_json(), encoding="utf-8")
    command = [
        "run",
        "--opencode",
        str(executable),
        "--packet",
        str(source),
        "--out",
        str(out),
        "--use-console-key",
    ]
    assert _exit_code(command) != 0 and not _native_calls(audit)


@pytest.mark.parametrize("analyst_abstains", [True, False])
def test_native_abstention_and_jev_veto_are_completed_research_outcomes(
    packet: DeskPacket,
    tmp_path: Path,
    analyst_abstains: bool,
) -> None:
    executable, audit = _native_fixture(tmp_path, fault="abstained" if analyst_abstains else "")
    requests: list[httpx.Request] = []

    def withhold(request: httpx.Request) -> httpx.Response:
        _assert_jev_request(request)
        requests.append(request)
        return httpx.Response(200, json=_jev_json(counterevidence=0.91))

    receipt = run_desk(
        packet,
        OpenCodeAnalyst(executable),
        reviewer=JevReviewer(transport=httpx.MockTransport(withhold)),
        response_mode="selection-v1",
    )
    assert receipt.status == "abstained" and receipt.error is None
    assert receipt.selection is not None
    if analyst_abstains:
        assert receipt.selection.selected_aliases == () and receipt.review is None
        assert not requests and len(receipt.attempts) == 1
    else:
        assert receipt.selection.selected_aliases == (1,)
        assert receipt.review is not None and not receipt.review.accepted
        assert len(requests) == 1 and len(receipt.attempts) == 2
    assert all(attempt.status == "completed" for attempt in receipt.attempts)
    assert [entry["phase"] for entry in _native_calls(audit)] == ["models", "run"]
    verify_desk_receipt(receipt, packet)


def test_legacy_usage_fields_still_hash_and_verify_without_transport_metadata(
    packet: DeskPacket,
) -> None:
    fields = {
        "schema_version": "aegis-desk-v1",
        "created_at": _CUTOFF,
        "packet_hash": canonical_sha256(packet),
        "dataset_kind": "synthetic",
        "as_of": _CUTOFF,
        "eligible_source_ids": [_SOURCE_ID],
        "withheld_source_ids": ["later-amendment"],
        "status": "abstained",
        "answer": {"status": "abstained", "findings": [], "reason": "Insufficient evidence."},
        "review": None,
        "attempts": [
            {
                "role": "analyst",
                "status": "completed",
                "input_hash": "a" * 64,
                "response_hash": "b" * 64,
                "model": "legacy-local",
                "requested_model": "legacy-local",
                "provider": "local",
                "prompt_tokens": 16,
                "completion_tokens": 5,
                "total_tokens": 21,
                "latency_ms": 5.25,
                "error": None,
                "provider_code": None,
            }
        ],
        "error": None,
    }
    digest = canonical_sha256(fields)
    old_bytes = canonical_json(fields | {"receipt_hash": digest})
    receipt = DeskReceipt.model_validate_json(old_bytes)
    assert receipt.attempts[0].transport_audit is None and receipt.receipt_hash == digest
    assert canonical_json(receipt.model_dump(exclude={"policy_application"})) == old_bytes
    verify_desk_receipt(receipt, packet)
