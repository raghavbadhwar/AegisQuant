from __future__ import annotations

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from apps.terminal_api import _fixture_desk_report, create_app
from apps.terminal_runs import (
    PaperRunCommand,
    PaperRunConflict,
    PaperRunIntegrityError,
    PaperRunNotFound,
    SavedBacktestStore,
    plan_paper_run,
)

PROMPT = "Backtest AAPL, MSFT from 2024-01-01 to 2024-03-31 weekly"


def test_terminal_replay_keeps_the_socket_guard_out_of_the_http_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden_in_http_process() -> None:
        pytest.fail("The replay socket guard must run outside the HTTP process.")

    monkeypatch.setattr("aegis.harness.graph.deny_network_io", forbidden_in_http_process)
    _fixture_desk_report.cache_clear()
    try:
        assert _fixture_desk_report().audit_status == "approved"
    finally:
        _fixture_desk_report.cache_clear()


def test_plan_normalizes_parameters_and_cost_stress() -> None:
    plan = plan_paper_run(
        "  backtest msft, aapl from 2024-01-01 to 2024-03-31 WEEKLY with doubled costs "
    )
    assert plan.tickers == ("AAPL", "MSFT")
    assert plan.cadence == "weekly"
    assert plan.cost_multiplier == 2
    assert plan.start.isoformat() == "2024-01-01"
    assert plan.end.isoformat() == "2024-03-31"


@pytest.mark.parametrize(
    "prompt",
    [
        PROMPT.replace("MSFT", "SPY"),
        PROMPT.replace("MSFT", "aapl"),
        PROMPT.replace("2024-03-31", "2024-02-30"),
        PROMPT.replace("2024-03-31", "2023-12-31"),
        PROMPT.replace("2024-01-01", "2022-01-01"),
        PROMPT.replace("2024-03-31 weekly", "2025-12-31 daily"),
        PROMPT.replace("weekly", "hourly"),
        PROMPT + " and buy at the open",
    ],
)
def test_plan_denies_unsupported_inputs(prompt: str) -> None:
    with pytest.raises(ValueError):
        plan_paper_run(prompt)


def test_saved_run_reopens_and_computes_only_aligned_deltas(tmp_path: Path) -> None:
    path = tmp_path / "runs.sqlite"
    initial = SavedBacktestStore(path)
    base = initial.save(PaperRunCommand(prompt=PROMPT, operation_id="first"))
    stress = initial.save(
        PaperRunCommand(prompt=PROMPT + " with doubled costs", operation_id="stress")
    )
    different = initial.save(
        PaperRunCommand(prompt=PROMPT.replace("AAPL, MSFT", "NVDA"), operation_id="other")
    )
    reopened = SavedBacktestStore(path)
    assert reopened.get(base.summary.run_id) == base
    assert reopened.get(stress.summary.run_id).result.digest() == stress.summary.result_digest
    assert reopened.list() == (different.summary, stress.summary, base.summary)
    compared = reopened.compare(base.summary.run_id, stress.summary.run_id)
    assert compared.comparison_note is None
    assert compared.deltas is not None
    assert (
        compared.deltas.total_cost
        == stress.result.metrics.total_cost - base.result.metrics.total_cost
    )
    assert compared.deltas.total_cost > 0
    assert compared.deltas.benchmark_return == 0
    assert compared.deltas.cycles == 0
    incompatible = reopened.compare(base.summary.run_id, different.summary.run_id)
    assert incompatible.deltas is None
    assert incompatible.comparison_note is not None
    assert all(record.case.mode == "historical" for record in base.result.records)
    with pytest.raises(PaperRunNotFound):
        reopened.get("unavailable")


def test_retry_returns_original_result_and_conflict_is_distinct(tmp_path: Path) -> None:
    path = tmp_path / "runs.sqlite"
    command = PaperRunCommand(
        prompt=PROMPT.replace("2024-03-31", "2024-01-12"), operation_id="retry"
    )
    store = SavedBacktestStore(path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(store.save, (command, command))
    assert first == second
    reopened = SavedBacktestStore(path)
    equivalent = command.model_copy(
        update={"prompt": command.prompt.replace("AAPL, MSFT", "msft,aapl")}
    )
    assert reopened.save(equivalent) == first
    assert reopened.list() == (first.summary,)
    conflict = command.model_copy(update={"prompt": command.prompt + " with doubled costs"})
    with pytest.raises(PaperRunConflict):
        reopened.save(conflict)


def test_hash_mismatch_is_rejected_on_reopen_and_list(tmp_path: Path) -> None:
    path = tmp_path / "runs.sqlite"
    store = SavedBacktestStore(path)
    run = store.save(
        PaperRunCommand(prompt=PROMPT.replace("2024-03-31", "2024-01-12"), operation_id="seal")
    )
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "UPDATE saved_paper_runs SET receipt_json = '{}' WHERE run_id = ?",
            (run.summary.run_id,),
        )
    with pytest.raises(PaperRunIntegrityError, match="Content hash mismatch"):
        store.get(run.summary.run_id)
    with pytest.raises(PaperRunIntegrityError, match="Content hash mismatch"):
        store.list()


def test_workspace_accepts_structured_plans_and_cross_form_retries(tmp_path: Path) -> None:
    async def scenario() -> None:
        spec = {
            "tickers": ["msft", "AAPL"],
            "start": "2024-01-01",
            "end": "2024-01-12",
            "cadence": "weekly",
            "cost_multiplier": 2,
        }
        expected_prompt = (
            "Backtest AAPL, MSFT from 2024-01-01 to 2024-01-12 weekly with doubled costs"
        )
        older_prompt = expected_prompt.replace("AAPL, MSFT", "msft,aapl")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(tmp_path)), base_url="http://localhost"
        ) as client:
            plan = await client.post("/v1/workspace/plan", json={"spec": spec})
            assert plan.status_code == 200
            assert plan.json() == {"kind": "backtest", "spec": spec | {"tickers": ["AAPL", "MSFT"]}}
            saved = await client.post(
                "/v1/workspace/runs", json={"spec": spec, "operation_id": "structured"}
            )
            assert saved.status_code == 201
            summary = saved.json()["summary"]
            assert summary["prompt"] == expected_prompt
            assert summary["spec"] == plan.json()["spec"]
            legacy = await client.post(
                "/v1/workspace/runs", json={"prompt": older_prompt, "operation_id": "legacy"}
            )
            assert legacy.status_code == 201
            assert legacy.json()["summary"]["prompt"] == older_prompt
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(tmp_path)), base_url="http://localhost"
        ) as reopened:
            structured_retry = await reopened.post(
                "/v1/workspace/runs", json={"prompt": older_prompt, "operation_id": "structured"}
            )
            assert structured_retry.status_code == 201
            assert structured_retry.json() == saved.json()
            legacy_retry = await reopened.post(
                "/v1/workspace/runs", json={"spec": spec, "operation_id": "legacy"}
            )
            assert legacy_retry.status_code == 201
            assert legacy_retry.json() == legacy.json()
            changed_plan = await reopened.post(
                "/v1/workspace/runs",
                json={"spec": spec | {"cost_multiplier": 1}, "operation_id": "structured"},
            )
            assert changed_plan.status_code == 409
            export = await reopened.get(f"/v1/workspace/runs/{summary['run_id']}/receipt.json")
            assert export.status_code == 200
            assert export.json()["summary"] == summary
            initial = export.json()["result"]["records"][0]["equity_before"]
            peak = benchmark_peak = initial
            points = structured_retry.json()["series"]
            for point in points:
                nav, benchmark = point["portfolio_nav"], point["benchmark_nav"]
                peak = max(peak, nav)
                benchmark_peak = max(benchmark_peak, benchmark)
                assert point["drawdown"] == pytest.approx((nav - peak) / peak)
                assert point["benchmark_drawdown"] == pytest.approx(
                    (benchmark - benchmark_peak) / benchmark_peak
                )
            assert min(point["drawdown"] for point in points) == pytest.approx(
                -summary["metrics"]["max_drawdown"]
            )
            listing = await reopened.get("/v1/workspace/runs")
            assert listing.status_code == 200
            assert len(listing.json()) == 2

    asyncio.run(scenario())


def test_workspace_rejects_ambiguous_or_invalid_structured_requests(tmp_path: Path) -> None:
    async def scenario() -> None:
        spec = {
            "tickers": ["AAPL"],
            "start": "2024-01-01",
            "end": "2024-01-12",
            "cadence": "weekly",
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(tmp_path)), base_url="http://localhost"
        ) as client:
            for shape in (
                {},
                {"prompt": PROMPT, "spec": spec},
                {"spec": spec | {"tickers": ["AAPL", "SPY"]}},
                {"spec": spec | {"start": 1704067200}},
                {"spec": spec | {"cost_multiplier": True}},
                {"spec": spec | {"cost_multiplier": 3}},
            ):
                plan = await client.post("/v1/workspace/plan", json=shape)
                assert plan.status_code == 422
                save = await client.post(
                    "/v1/workspace/runs", json=shape | {"operation_id": "denied"}
                )
                assert save.status_code == 422
            listing = await client.get("/v1/workspace/runs")
            assert listing.json() == []

    asyncio.run(scenario())
