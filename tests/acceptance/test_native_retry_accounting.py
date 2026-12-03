"""Replay synthetic native retries with independent wire-accounting assertions."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest

from aegis.contracts import canonical_json
from aegis.harness import desk_qualification as qualification
from aegis.harness.desk_native_completions import (
    NativeCompletionApproval,
    NativeCompletionManifest,
    build_tradingagents_completion_manifest,
)
from aegis.quant_research.hashing import build_hashed

_EVIDENCE = Path(__file__).resolve().parents[2] / "docs/factory/evidence"
_NATIVE = _EVIDENCE / "native-free-synthetic/canonical"
_SUITE = _EVIDENCE / "matched-free-selection-v2/suite.json"
_TRACE_HASH = "18187c8a0a52967298d02e9204fbe752d9da19b7fa3459f805d279be1127757e"
_RECORD_HASHES = (
    "bd60ae4164854af9bf84683e8a2bdacb65d1902981cfa7499c63d2ee6c2c2ae1",
    "045c6d2b30e710b27450b88c7e47b7a5b960802cca015e5a28f8a93b7d6a5655",
    "4e903c2145869a2d3bd4e5d8219efeef7e13febeaca9512c24c9354fcf9720cd",
    "8f7aa205d919216c69e8c1bfda41ae9cbc6977e9135f9bee7e52745e5a344f3c",
)
_WIRE = {
    "model_attempts": 4,
    "prompt_tokens_reported": 4,
    "completion_tokens_reported": 4,
    "latency_attempts_reported": 4,
    "prompt_tokens": 4492,
    "completion_tokens": 1177,
    "latency_ms": 14017.822635,
}


def _digest(body: bytes) -> str:
    return sha256(body).hexdigest()


def _suite() -> qualification.QualificationSuite:
    whole = qualification.QualificationSuite.model_validate_json(_SUITE.read_bytes())
    return build_hashed(
        qualification.QualificationSuite,
        suite_id="synthetic-native-retry-check",
        dataset_kind="synthetic",
        cases=tuple(case for case in whole.cases if case.case_id == "corroborated-target"),
    )


def _trace() -> dict:
    original = (_NATIVE / "corroborated-target.live.json").read_bytes()
    assert _digest(original) == _TRACE_HASH
    trace = json.loads(original)
    trace["adapter_sha256"] = _digest((_NATIVE / "adapter-sources.json").read_bytes())
    for index, (call, receipt_hash) in enumerate(
        zip(trace["runs"][0]["calls"], _RECORD_HASHES, strict=True), start=3
    ):
        raw = (_NATIVE / f"provider-call-{index}.json").read_bytes()
        assert _digest(raw) == receipt_hash
        receipt = json.loads(raw)
        assert receipt["request_sha256"] == call["request_sha256"]
        for key in (
            "served_model",
            "prompt_tokens",
            "completion_tokens",
            "latency_ms",
            "finish_reason",
        ):
            call[key] = receipt[key]
    return trace


def _inputs(trace: dict) -> tuple[bytes, NativeCompletionApproval]:
    # JSON serialization allows nonfinite tokens for the negative latency case.
    raw = (json.dumps(trace, sort_keys=True, separators=(",", ":")) + "\n").encode()
    approval = NativeCompletionApproval(
        route_id="synthetic-native-retry-check",
        reviewer_id="fixture-accounting-reviewer",
        revision=trace["revision"],
        adapter_sha256=trace["adapter_sha256"],
        expected_model="nvidia/nemotron-3.5-super-vl:free",
        trace_sha256=(_digest(raw),),
    )
    return raw, approval


def _build(trace: dict) -> NativeCompletionManifest:
    raw, approval = _inputs(trace)
    return build_tradingagents_completion_manifest(approval, (raw,))


def _native_args(tmp_path: Path, trace: dict) -> list[str]:
    raw, approval = _inputs(trace)
    trace_file = tmp_path / "trace.json"
    trace_file.write_bytes(raw)
    approval_file = tmp_path / "approval.json"
    approval_file.write_text(canonical_json(approval), encoding="utf-8")
    return ["native-completions", "--approval", str(approval_file), "--trace", str(trace_file)]


def test_native_retry_score_keeps_repeated_hashes_and_all_observed_wire_usage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite()
    trace = _trace()
    (run,) = trace["runs"]
    assert run["outcome"]["usage"]["inputTokens"] == 2086
    assert run["outcome"]["usage"]["outputTokens"] == 409
    assert len({call["request_sha256"] for call in run["calls"]}) == 2

    qualification.main(_native_args(tmp_path, trace))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(capsys.readouterr().out, encoding="utf-8")
    suite_file = tmp_path / "suite.json"
    suite_file.write_text(canonical_json(suite), encoding="utf-8")
    qualification.main(
        [
            "score",
            "--suite",
            str(suite_file),
            "--left",
            "deterministic",
            "--right",
            str(manifest),
            "--right-sha256",
            _digest(manifest.read_bytes()),
        ]
    )
    report = qualification.QualificationReport.model_validate_json(capsys.readouterr().out)
    assert report == qualification.qualify_desk(suite, "deterministic", _build(trace))
    (case,) = report.cases
    assert report.evidence_scope == "synthetic_only"
    assert case.right.outcome == "operating_failure"
    assert report.right.overall.operating_failures == 1
    for usage in (case.right.usage, report.right.usage):
        assert usage.model_dump() == pytest.approx(_WIRE, rel=0, abs=1e-9)
    (entry,) = json.loads(manifest.read_bytes())["outcomes"]
    assert json.loads(entry["raw_trace"]) == trace
    assert (
        run["outcome"]["answer"]
        == json.loads((_NATIVE / "corroborated-target.live.json").read_bytes())["runs"][0][
            "outcome"
        ]["answer"]
    )


def test_valid_fixture_answer_uses_the_same_scoring_with_retry_telemetry() -> None:
    suite = _suite()
    trace = _trace()
    (run,) = trace["runs"]
    # Exercise the valid-answer path with a synthetic counterfactual. The
    # archived answer remains untouched and is checked separately above.
    fixture_answer = suite.cases[0].reference.model_dump_json()
    run["outcome"]["answer"] = fixture_answer
    run["events"][-1]["event"]["answer"] = fixture_answer
    report = qualification.qualify_desk(suite, "deterministic", _build(trace))
    assert report.cases[0].right.outcome == "exact_match"
    assert report.right.overall.correct_cases == 1
    assert report.right.usage.model_dump() == pytest.approx(_WIRE, rel=0, abs=1e-9)


@pytest.mark.parametrize("finish_reason", ["absent", None, "tool_calls", "stop"])
def test_calls_without_a_length_disposition_retain_accepted_usage(
    finish_reason: str | None,
) -> None:
    trace = _trace()
    (run,) = trace["runs"]
    first, _, _, last = run["calls"]
    run["calls"] = [first, last]
    if finish_reason == "absent":
        del first["finish_reason"]
        del last["finish_reason"]
    elif finish_reason is None:
        first["finish_reason"] = None
    elif finish_reason == "tool_calls":
        del last["finish_reason"]
    else:
        del first["finish_reason"]
    report = qualification.qualify_desk(_suite(), "deterministic", _build(trace))
    assert report.right.usage.model_attempts == 2
    assert report.right.usage.prompt_tokens == 2086
    assert report.right.usage.completion_tokens == 409
    assert report.right.usage.latency_ms == pytest.approx(4259.486274, rel=0, abs=1e-9)


@pytest.mark.parametrize(
    "field",
    [
        "finish_reason",
        "served_model",
        "request_sha256",
        "prompt_tokens",
        "completion_tokens",
        "latency_ms",
    ],
)
def test_retry_does_not_allow_missing_finish_reason_or_telemetry(field: str) -> None:
    trace = _trace()
    del trace["runs"][0]["calls"][1][field]
    with pytest.raises(ValueError):
        _build(trace)


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("finish_reason", None),
        ("finish_reason", "stop"),
        ("finish_reason", "unknown"),
        ("served_model", "unapproved-fallback"),
        ("prompt_tokens", 1203.0),
        ("completion_tokens", -1),
        ("latency_ms", float("inf")),
    ],
)
def test_retry_does_not_allow_conflicting_or_malformed_telemetry(
    field: str, replacement: object
) -> None:
    trace = _trace()
    trace["runs"][0]["calls"][1][field] = replacement
    with pytest.raises(ValueError):
        _build(trace)


@pytest.mark.parametrize("change", ["event-only", "all-attempt-totals", "no-accepted-call"])
def test_outcome_and_terminal_event_reconcile_with_at_least_one_accepted_call(change: str) -> None:
    trace = _trace()
    (run,) = trace["runs"]
    outcome_total = run["outcome"]["usage"]
    terminal_total = run["events"][-1]["event"]["usage"]
    if change == "event-only":
        terminal_total["outputTokens"] += 1
    elif change == "all-attempt-totals":
        for usage in (outcome_total, terminal_total):
            usage["inputTokens"] = 4492
            usage["outputTokens"] = 1177
    else:
        for call in run["calls"]:
            call["finish_reason"] = "length"
        for usage in (outcome_total, terminal_total):
            usage["inputTokens"] = usage["outputTokens"] = 0
    with pytest.raises(ValueError):
        _build(trace)


@pytest.mark.parametrize("run_count", [0, 2])
def test_invalid_native_run_count_is_an_input_error_even_with_a_new_approval(
    run_count: int, tmp_path: Path
) -> None:
    trace = json.loads((_NATIVE / "reported-inventory.bound-trace.json").read_bytes())
    trace["runs"] *= run_count
    with pytest.raises(ValueError):
        _build(trace)
    with pytest.raises(SystemExit) as error:
        qualification.main(_native_args(tmp_path, trace))
    assert error.value.code == 2


def test_no_retry_archived_inventory_paired_report_replays_byte_for_byte(
    capsys: pytest.CaptureFixture[str],
) -> None:
    manifest = _NATIVE / "inventory.manifest.json"
    qualification.main(
        [
            "score",
            "--suite",
            str(_NATIVE / "inventory.suite.json"),
            "--left",
            "deterministic",
            "--right",
            str(manifest),
            "--right-sha256",
            _digest(manifest.read_bytes()),
        ]
    )
    assert capsys.readouterr().out.encode() == (_NATIVE / "inventory.paired.json").read_bytes()
