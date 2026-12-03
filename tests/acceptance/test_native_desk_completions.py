"""Independently exercise offline native comparison using manufactured traces."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness import desk_qualification as qualification
from aegis.harness.desk_contracts import (
    DeskAnswer,
    DeskCitation,
    DeskEvidence,
    DeskFinding,
    DeskPacket,
)
from aegis.quant_research.hashing import build_hashed

_REVISION = "121265d18d467ac717f7af99cb0d669c15d2e73c"
_ENGINE = "tradingagents-native-v1.0.1"
_ADAPTER_HASH = "1" * 64
_MODEL = "manufactured-free-capture-fixture"
_CUTOFF = datetime(2025, 8, 1, 12, 30, 14, 40329, tzinfo=UTC)
_ANSWER = "Quarter-end inventory was $210 million."


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _evidence(name: str, text: str, offset: int = 0) -> DeskEvidence:
    return DeskEvidence(
        source_id=name,
        text=text,
        content_hash=_digest(text.encode()),
        available_at=_CUTOFF + timedelta(microseconds=offset),
    )


def _suite() -> qualification.QualificationSuite:
    findings = (
        DeskFinding(
            text=_ANSWER,
            citations=(DeskCitation(source_id="original", quote=_ANSWER),),
        ),
    )
    cases = (
        (
            "inventory",
            "What was the quarter-end inventory?",
            (
                _evidence("original", _ANSWER),
                _evidence("unrelated", "Long-term debt was $100 million.", -1),
                _evidence("next", "Quarter-end inventory was $212 million.", 1),
                _evidence("later", "Quarter-end inventory was $215 million.", 2),
            ),
            DeskAnswer(status="answered", findings=findings),
        ),
        (
            "goodwill",
            "What was the goodwill impairment?",
            (_evidence("unavailable", "Goodwill impairment was $15 million.", 1),),
            DeskAnswer(status="abstained", reason="No impairment evidence was eligible."),
        ),
    )
    return build_hashed(
        qualification.QualificationSuite,
        suite_id="native-completions-fixture",
        dataset_kind="synthetic",
        cases=tuple(
            build_hashed(
                qualification.QualificationCase,
                case_id=case_id,
                packet=DeskPacket(
                    question=question,
                    as_of=_CUTOFF,
                    dataset_kind="synthetic",
                    evidence=evidence,
                ),
                reference=answer,
                reviewer_id="fixture-label-reviewer",
            )
            for case_id, question, evidence, answer in cases
        ),
    )


def _trace_body(case: qualification.QualificationCase) -> dict:
    packet = case.packet
    return {
        "route": _ENGINE,
        "revision": _REVISION,
        "adapter_sha256": _ADAPTER_HASH,
        "runs": [
            {
                "case_id": case.case_id,
                "packet_sha256": canonical_sha256(packet),
                "model": _MODEL,
                "mode": "loopback",
                "fixed_clock": packet.as_of.isoformat(),
                "eligible": [
                    {"source_id": source.source_id, "content_hash": source.content_hash}
                    for source in packet.eligible()
                ],
                "withheld_source_ids": [
                    source.source_id
                    for source in packet.evidence
                    if source.available_at > packet.as_of
                ],
                "calls": [
                    {
                        "request_sha256": digest_char * 64,
                        "model": _MODEL,
                        "served_model": _MODEL,
                        "stream": True,
                        "prompt_tokens": prompt,
                        "completion_tokens": completion,
                        "latency_ms": latency,
                    }
                    for digest_char, prompt, completion, latency in (
                        ("2", 20, 3, 0.5),
                        ("3", 29, 4, 10.25),
                    )
                ],
                "outcome": {
                    "status": "completed",
                    "answer": case.reference.model_dump_json(),
                    "usage": {"inputTokens": 49, "outputTokens": 7},
                },
            }
        ],
    }


def _raw(body: dict) -> bytes:
    # Formatting and trailing whitespace belong to the approved raw bytes.
    return (json.dumps(body, indent=2) + "\n \n").encode()


def _approval(traces: tuple[bytes, ...]) -> dict:
    return {
        "route_id": _ENGINE,
        "reviewer_id": "fixture-transport-reviewer",
        "revision": _REVISION,
        "adapter_sha256": _ADAPTER_HASH,
        "expected_model": _MODEL,
        "trace_sha256": [_digest(trace) for trace in traces],
    }


def _build_args(
    directory: Path, traces: tuple[bytes, ...], approval: dict | None = None
) -> list[str]:
    approval_file = directory / "capture-approval.json"
    approval_file.write_text(canonical_json(_approval(traces) if approval is None else approval))
    args = ["native-completions", "--approval", str(approval_file)]
    for index, raw in enumerate(traces):
        file = directory / f"trace-{index}.json"
        file.write_bytes(raw)
        args.extend(("--trace", str(file)))
    return args


def _build(directory: Path, traces: tuple[bytes, ...], capsys: pytest.CaptureFixture[str]) -> Path:
    qualification.main(_build_args(directory, traces))
    manifest = directory / "native-completions.json"
    manifest.write_text(capsys.readouterr().out, encoding="utf-8")
    return manifest


def _score_args(
    directory: Path,
    suite: qualification.QualificationSuite,
    manifest: Path,
    *,
    left: bool = False,
) -> list[str]:
    frozen = directory / "suite.json"
    frozen.write_text(canonical_json(suite), encoding="utf-8")
    return [
        "score",
        "--suite",
        str(frozen),
        "--left",
        str(manifest) if left else "deterministic",
        "--right",
        "deterministic" if left else str(manifest),
    ]


def _score(
    args: list[str], manifest: Path, capsys: pytest.CaptureFixture[str], *, left: bool = False
) -> qualification.QualificationReport:
    digest_opt = "--left-sha256" if left else "--right-sha256"
    qualification.main([*args, digest_opt, _digest(manifest.read_bytes())])
    return qualification.QualificationReport.model_validate_json(capsys.readouterr().out)


def _assert_rejected(args: list[str]) -> None:
    with pytest.raises(SystemExit) as result:
        qualification.main(args)
    assert result.value.code == 2


def test_native_completed_answers_use_the_existing_paired_scorer_and_preserve_wire_usage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite()
    # Trace argument order differs from scoring order.
    traces = tuple(_raw(_trace_body(case)) for case in reversed(suite.cases))
    manifest_path = _build(tmp_path, traces, capsys)
    fixture = json.loads(manifest_path.read_bytes())
    assert fixture["schema_version"] == "aegis-tradingagents-completions-v1"
    assert {_digest(body) for body in traces} == {
        row["trace_sha256"] for row in fixture["outcomes"]
    }
    assert set(traces) == {row["raw_trace"].encode() for row in fixture["outcomes"]}
    assert fixture["approval"] == _approval(traces)

    args = _score_args(tmp_path, suite, manifest_path)
    report = _score(args, manifest_path, capsys)
    repeated = _score(args, manifest_path, capsys)
    assert report == repeated
    assert report.evidence_scope == "synthetic_only"
    assert report.right.manifest_hash == fixture["content_hash"]
    first, second = report.cases
    assert [first.case_id, second.case_id] == ["inventory", "goodwill"]
    assert first.right.outcome == "exact_match" and second.right.outcome == "valid_abstention"
    expected_case_usage = {
        "model_attempts": 2,
        "prompt_tokens_reported": 2,
        "completion_tokens_reported": 2,
        "latency_attempts_reported": 2,
        "prompt_tokens": 49,
        "completion_tokens": 7,
        "latency_ms": 10.75,
    }
    assert first.right.usage.model_dump() == second.right.usage.model_dump() == expected_case_usage
    assert report.right.usage.model_dump() == {
        key: 2 * value for key, value in expected_case_usage.items()
    }
    assert report.left.usage.model_attempts == 0
    assert report.right.overall.correct_cases == 2

    args = _score_args(tmp_path, suite, manifest_path, left=True)
    swapped = _score(args, manifest_path, capsys, left=True)
    assert swapped.left == report.right and swapped.right == report.left


def test_library_build_and_score_agree_with_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from aegis.harness.desk_native_completions import (
        NativeCompletionApproval,
        build_tradingagents_completion_manifest,
    )

    suite = _suite()
    traces = tuple(_raw(_trace_body(case)) for case in suite.cases)
    manifest = build_tradingagents_completion_manifest(
        NativeCompletionApproval.model_validate(_approval(traces)), traces
    )
    manifest_path = _build(tmp_path, traces, capsys)
    assert manifest_path.read_text() == canonical_json(manifest) + "\n"
    cli = _score(_score_args(tmp_path, suite, manifest_path), manifest_path, capsys)
    assert qualification.qualify_desk(suite, "deterministic", manifest) == cli


@pytest.mark.parametrize("wrong_pin", ["omitted", "wrong-side", "self-hash", "changed-file"])
def test_completion_scoring_requires_the_correct_side_and_exact_manifest_bytes(
    wrong_pin: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite()
    traces = tuple(_raw(_trace_body(case)) for case in suite.cases)
    manifest = _build(tmp_path, traces, capsys)
    file_pin = _digest(manifest.read_bytes())
    args = _score_args(tmp_path, suite, manifest)
    if wrong_pin == "wrong-side":
        args.extend(("--left-sha256", file_pin))
    elif wrong_pin == "self-hash":
        args.extend(("--right-sha256", json.loads(manifest.read_bytes())["content_hash"]))
    elif wrong_pin == "changed-file":
        manifest.write_bytes(manifest.read_bytes() + b"\n")
        args.extend(("--right-sha256", file_pin))
    _assert_rejected(args)


@pytest.mark.parametrize(
    "defect",
    ["bytes", "missing", "duplicate-input", "duplicate-approval", "reviewer", "adapter", "model"],
)
def test_native_import_requires_exact_independent_approval_coverage(
    defect: str, tmp_path: Path
) -> None:
    suite = _suite()
    traces = tuple(_raw(_trace_body(case)) for case in suite.cases)
    approval = _approval(traces)
    if defect == "bytes":
        traces = (traces[0], traces[1] + b"\n")
    elif defect == "missing":
        traces = traces[:1]
    elif defect == "duplicate-input":
        traces = (*traces, traces[0])
    elif defect == "duplicate-approval":
        approval["trace_sha256"].append(_digest(traces[0]))
    elif defect == "reviewer":
        approval["reviewer_id"] = " \t"
    elif defect == "adapter":
        approval["adapter_sha256"] = "6" * 64
    else:
        approval["expected_model"] = "different-from-wire"
    _assert_rejected(_build_args(tmp_path, traces, approval))


@pytest.mark.parametrize(
    "defect",
    [
        "unknown-model",
        "missing-served",
        "requested-model",
        "wrong-revision",
        "wrong-adapter",
        "non-streaming",
        "token-string",
        "token-fraction",
        "token-boolean",
        "negative-token",
        "negative-latency",
        "nonfinite-latency",
        "total-usage",
        "empty-calls",
        "multiple-runs",
        "oversized",
    ],
)
def test_approved_observation_still_requires_real_served_identity_and_reconciled_usage(
    defect: str, tmp_path: Path
) -> None:
    case = _suite().cases[0]
    trace = _trace_body(case)
    (run,) = trace["runs"]
    first = run["calls"][0]
    if defect == "unknown-model":
        first["served_model"] = "fallback-model"
    elif defect == "missing-served":
        del first["served_model"]
    elif defect == "requested-model":
        run["model"] = "different-configuration"
    elif defect == "wrong-revision":
        trace["revision"] = "a" * 40
    elif defect == "wrong-adapter":
        trace["adapter_sha256"] = "8" * 64
    elif defect == "non-streaming":
        first["stream"] = False
    elif defect == "token-string":
        first["prompt_tokens"] = "20"
    elif defect == "token-fraction":
        first["completion_tokens"] = 3.0
    elif defect == "token-boolean":
        first["prompt_tokens"] = True
    elif defect == "negative-token":
        first["prompt_tokens"] = -1
        run["outcome"]["usage"]["inputTokens"] = 28
    elif defect == "negative-latency":
        first["latency_ms"] = -0.01
    elif defect == "nonfinite-latency":
        first["latency_ms"] = float("nan")
    elif defect == "total-usage":
        run["outcome"]["usage"]["outputTokens"] = 8
    elif defect == "empty-calls":
        run["calls"] = []
        run["outcome"]["usage"] = {"inputTokens": 0, "outputTokens": 0}
    elif defect == "multiple-runs":
        trace["runs"].append(_trace_body(_suite().cases[1])["runs"][0])
    raw = _raw(trace)
    if defect == "oversized":
        raw += b" " * 65537
    _assert_rejected(_build_args(tmp_path, (raw,)))


@pytest.mark.parametrize(
    "defect",
    [
        "packet",
        "cutoff",
        "source-hash",
        "eligible-order",
        "withheld-order",
        "future-citation",
        "quote",
    ],
)
def test_fresh_approval_and_file_pin_cannot_override_packet_or_citation_integrity(
    defect: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite()
    first, second = (_trace_body(case) for case in suite.cases)
    (run,) = first["runs"]
    if defect == "packet":
        run["packet_sha256"] = "a" * 64
    elif defect == "cutoff":
        run["fixed_clock"] = (_CUTOFF + timedelta(microseconds=1)).isoformat()
    elif defect == "source-hash":
        run["eligible"][0]["content_hash"] = "0" * 64
    elif defect == "eligible-order":
        run["eligible"].reverse()
    elif defect == "withheld-order":
        run["withheld_source_ids"].reverse()
    else:
        evidence = suite.cases[0].packet.evidence[2]
        source_id, text = (
            (evidence.source_id, evidence.text)
            if defect == "future-citation"
            else ("original", "A complete invented quote.")
        )
        answer = DeskAnswer(
            status="answered",
            findings=(
                DeskFinding(text=text, citations=(DeskCitation(source_id=source_id, quote=text),)),
            ),
        )
        run["outcome"]["answer"] = answer.model_dump_json()
    manifest = _build(tmp_path, (_raw(first), _raw(second)), capsys)
    args = _score_args(tmp_path, suite, manifest)
    _assert_rejected([*args, "--right-sha256", _digest(manifest.read_bytes())])


@pytest.mark.parametrize("model_answer", ["{", '{"status":"answered","findings":[]}'])
def test_malformed_answers_charge_observed_usage_but_never_earn_abstention_credit(
    model_answer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite()
    first, second = (_trace_body(case) for case in suite.cases)
    second["runs"][0]["outcome"]["answer"] = model_answer
    manifest = _build(tmp_path, (_raw(first), _raw(second)), capsys)
    report = _score(_score_args(tmp_path, suite, manifest), manifest, capsys)
    refused = report.cases[1]
    assert refused.reference_status == "abstained"
    assert refused.right.outcome == "operating_failure"
    assert refused.right.usage.model_attempts == 2
    assert refused.right.usage.prompt_tokens == 49
    assert refused.right.usage.latency_ms == 10.75
    assert report.right.overall.valid_abstentions == 0


@pytest.mark.parametrize("defect", ["scripted", "unknown-mode", "incomplete"])
def test_unqualified_modes_and_unfinished_turns_cannot_earn_completion_credit(
    defect: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite()
    first, second = (_trace_body(case) for case in suite.cases)
    (run,) = first["runs"]
    if defect == "incomplete":
        run["outcome"]["status"] = "failed"
    else:
        run["mode"] = defect
    try:
        manifest = _build(tmp_path, (_raw(first), _raw(second)), capsys)
        report = _score(_score_args(tmp_path, suite, manifest), manifest, capsys)
    except SystemExit as result:
        assert result.code == 2
        return
    assert report.cases[0].right.outcome == "operating_failure"


def test_an_approved_subset_cannot_be_scored_as_the_full_paired_suite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite()
    manifest = _build(tmp_path, (_raw(_trace_body(suite.cases[0])),), capsys)
    args = _score_args(tmp_path, suite, manifest)
    _assert_rejected([*args, "--right-sha256", _digest(manifest.read_bytes())])


def test_resigning_outer_manifest_cannot_replace_raw_trace_under_the_old_approval(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _suite()
    traces = tuple(_raw(_trace_body(case)) for case in suite.cases)
    manifest = _build(tmp_path, traces, capsys)
    payload = json.loads(manifest.read_bytes())
    del payload["content_hash"]
    row = payload["outcomes"][0]
    row["raw_trace"] += "\n"
    row["trace_sha256"] = _digest(row["raw_trace"].encode())
    manifest.write_text(canonical_json(payload | {"content_hash": canonical_sha256(payload)}))
    args = _score_args(tmp_path, suite, manifest)
    _assert_rejected([*args, "--right-sha256", _digest(manifest.read_bytes())])
