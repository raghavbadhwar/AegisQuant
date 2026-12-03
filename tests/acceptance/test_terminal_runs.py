from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from apps.terminal_runs import (
    PaperRunCommand,
    PaperRunConflict,
    PaperRunIntegrityError,
    PaperRunNotFound,
    SavedBacktestStore,
    plan_paper_run,
)

PROMPT = "Backtest AAPL, MSFT from 2024-01-01 to 2024-03-31 weekly"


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
