"""Verify native operating failures with exact archived bytes, without model access."""

from __future__ import annotations

import json
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness import desk_qualification as qualification
from aegis.quant_research.hashing import build_hashed

_ROOT = Path(__file__).resolve().parents[2] / "docs/factory/evidence"
_FROZEN = _ROOT / "apple-q3-exploration"
_NATIVE = _ROOT / "apple-q3-deployed-comparison/native"
_TOKEN_ABSENT = ("prompt_tokens", "completion_tokens")
_TRACE_HASHES = {
    "apple-q3-inventory": "f312447a6b3273186c42a0e4489150693fe2d1d01e987df4f7d54e96049a13ba",
    "apple-q3-margin-before-cutoff": (
        "f24d5bad79387889a8afb53117bf54cdee7966cecd37ed782238b7c8b0493559"
    ),
    "apple-q3-margin": "b0e431bfd71ca9d9ae6305923ce5e0fa7009c3f394b96e7ee1151734bb1236c7",
    "apple-q3-receivables-withheld": (
        "af2813c07d3731008bbe6b17501bea81ad4ea48f509ec4fccde2607a5ee0ea06"
    ),
}


def _suite(partition: str) -> qualification.QualificationSuite:
    return qualification.QualificationSuite.model_validate_json(
        (_FROZEN / f"{partition}.suite.json").read_bytes()
    )


def _trace(case_id: str) -> bytes:
    body = (_NATIVE / f"{case_id}.json").read_bytes()
    assert sha256(body).hexdigest() == _TRACE_HASHES[case_id]
    return body


def _forged(body: bytes, kind: str) -> bytes:
    bundle = json.loads(body)
    (run,) = bundle["runs"]
    if kind == "different_packet":
        run["packet_sha256"] = "a" * 64
    elif kind == "different_cutoff":
        run["fixed_clock"] = "2025-08-02T00:00:00+00:00"
    elif kind == "eligible_binding":
        # Same source ID, wrong exact excerpt bytes.
        run["eligible"][0]["content_hash"] = "b" * 64
    elif kind == "withheld_binding":
        run["withheld_source_ids"] = []
    elif kind == "different_revision":
        bundle["revision"] = "c" * 40
    elif kind == "different_model":
        run["calls"][0]["model"] = "different-model"
    elif kind == "native_completion":
        run["outcome"]["status"] = "completed"
        run["outcome"]["answer"] = '{"status":"abstained","findings":[],"reason":"unsupported"}'
        run["outcome"].pop("error")
        run["events"][-1]["event"] = {"type": "turn.completed"}
    elif kind == "forged_failure":
        run["events"][-1]["event"]["error"]["message"] = "Network reset"
    elif kind == "final_usage_event":
        run["events"][-3]["event"] = {
            "type": "model.usage",
            "inputTokens": 10,
            "outputTokens": 4,
        }
    elif kind == "nonzero_initialized_usage":
        run["outcome"]["usage"]["inputTokens"] = 10
    elif kind == "invalid_raw_json":
        return body.replace(b'"revision":', b'"revision":"duplicate","revision":', 1)
    else:
        raise AssertionError(kind)
    return (canonical_json(bundle) + "\n").encode()


@pytest.mark.parametrize("partition", ["current", "cutoff"])
def test_existing_typed_manifests_still_replay_exact_scores(partition: str) -> None:
    suite = _suite(partition)
    manifest = qualification.QualificationManifest.model_validate_json(
        (_FROZEN / f"{partition}.qwen3-4b-15s.manifest.json").read_bytes()
    )
    archived = (_FROZEN / f"{partition}.qwen3-4b-15s.scores.json").read_bytes()
    paired = qualification.qualify_desk(suite, "deterministic", manifest)
    assert (canonical_json(paired) + "\n").encode() == archived


def _bridge(*bodies: bytes):
    from aegis.harness.desk_native_qualification import build_tradingagents_failure_manifest

    return build_tradingagents_failure_manifest(bodies)


@pytest.mark.parametrize("partition", ["current", "cutoff"])
def test_archived_native_timeouts_pair_without_abstention_credit_or_unreported_telemetry(
    partition: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite(partition)
    traces = tuple(_trace(case.case_id) for case in suite.cases)
    native = _bridge(*traces)
    assert _bridge(*traces) == native
    native_json = canonical_json(native)
    decoded = json.loads(native_json)
    assert decoded["schema_version"] == "aegis-tradingagents-failures-v1"
    assert decoded["route_id"] == "tradingagents-native-v1.0.1"
    outcomes = {row["case_id"]: row for row in decoded["outcomes"]}
    assert set(outcomes) == {case.case_id for case in suite.cases}
    for body, case in zip(traces, suite.cases, strict=True):
        (run,) = json.loads(body)["runs"]
        assert run["packet_sha256"] == canonical_sha256(case.packet)
        assert outcomes[case.case_id]["raw_trace"].encode("utf-8") == body
        assert outcomes[case.case_id]["trace_sha256"] == _TRACE_HASHES[case.case_id]

    report = qualification.qualify_desk(suite, "deterministic", native)
    assert report.right.manifest_hash == native.content_hash
    assert report.right.overall.operating_failures == len(suite.cases)
    assert report.right.overall.valid_abstentions == report.right.overall.correct_cases == 0
    assert report.right.usage.model_attempts == len(suite.cases)
    for side in (report.right.usage, *(case.right.usage for case in report.cases)):
        assert side.prompt_tokens_reported == side.completion_tokens_reported == 0
        assert side.latency_attempts_reported == 0 and side.latency_ms is None
        assert all(getattr(side, field) is None for field in _TOKEN_ABSENT)
    for case in report.cases:
        assert case.right.outcome == "operating_failure" and case.right.receipt_hash is None
        assert case.right.usage.model_attempts == 1
    if partition == "cutoff":
        (before,) = report.cases
        assert before.reference_status == "abstained"
        assert before.left.outcome == "valid_abstention" and before.change == "regressed"

    args = ["native-failures"]
    for case in suite.cases:
        args.extend(["--trace", str(_NATIVE / f"{case.case_id}.json")])
    qualification.main(args)
    exported = capsys.readouterr().out
    assert exported == native_json + "\n"
    raw_manifest = tmp_path / "native.json"
    raw_manifest.write_text(exported, encoding="utf-8")
    qualification.main(
        [
            "score",
            "--suite",
            str(_FROZEN / f"{partition}.suite.json"),
            "--left",
            "deterministic",
            "--right",
            str(raw_manifest),
        ]
    )
    assert capsys.readouterr().out == canonical_json(report) + "\n"


@pytest.mark.parametrize(
    "kind",
    [
        "different_packet",
        "different_cutoff",
        "eligible_binding",
        "withheld_binding",
        "different_revision",
        "different_model",
        "native_completion",
        "forged_failure",
        "final_usage_event",
        "nonzero_initialized_usage",
        "invalid_raw_json",
    ],
)
def test_native_bridge_rejects_forged_or_out_of_scope_trace(kind: str) -> None:
    valid = _trace("apple-q3-margin-before-cutoff")
    forged = _forged(valid, kind)
    assert forged != valid
    with pytest.raises(ValueError):
        _bridge(forged)


@pytest.mark.parametrize("changed", ["question", "cutoff"])
def test_frozen_native_manifest_refuses_rehashed_packet_or_cutoff_substitution(
    changed: str,
) -> None:
    cutoff_suite = _suite("cutoff")
    (case,) = cutoff_suite.cases
    native = _bridge(_trace(case.case_id))
    packet = case.packet.model_copy(
        update={
            "as_of": case.packet.as_of - timedelta(microseconds=1),
        }
        if changed == "cutoff"
        else {"question": "Use a different question on the same evidence."}
    )
    forged_case = build_hashed(
        qualification.QualificationCase,
        **(case.model_dump(exclude={"content_hash", "packet"}) | {"packet": packet}),
    )
    forged_suite = build_hashed(
        qualification.QualificationSuite,
        suite_id=cutoff_suite.suite_id,
        dataset_kind=cutoff_suite.dataset_kind,
        cases=(forged_case,),
    )
    with pytest.raises(ValueError):
        qualification.qualify_desk(forged_suite, "deterministic", native)


def test_native_deduplication_and_completeness_match_existing_paired_case_rules() -> None:
    body = _trace("apple-q3-inventory")
    with pytest.raises(ValueError):
        _bridge(body, body)
    manifest = _bridge(body)
    with pytest.raises(ValueError):
        qualification.qualify_desk(_suite("current"), "deterministic", manifest)


@pytest.mark.parametrize("tamper", ["outer_case_id", "raw_hash", "both_raw_and_hash"])
def test_rehashed_native_manifest_cannot_substitute_declared_case_or_raw_trace(
    tmp_path: Path, tamper: str
) -> None:
    native = _bridge(_trace("apple-q3-margin-before-cutoff"))
    payload = native.model_dump(exclude={"content_hash"})
    (row,) = payload["outcomes"]
    if tamper == "outer_case_id":
        row["case_id"] = "apple-q3-inventory"
    elif tamper == "raw_hash":
        row["trace_sha256"] = "a" * 64
    else:
        revised = row["raw_trace"] + "\n"
        row["raw_trace"] = revised
        row["trace_sha256"] = sha256(revised.encode("utf-8")).hexdigest()
    raw = tmp_path / "tampered-native.json"
    raw.write_text(canonical_json(payload | {"content_hash": canonical_sha256(payload)}))
    with pytest.raises(SystemExit) as refused:
        qualification.main(
            [
                "score",
                "--suite",
                str(_FROZEN / "cutoff.suite.json"),
                "--left",
                "deterministic",
                "--right",
                str(raw),
            ]
        )
    assert refused.value.code == 2
