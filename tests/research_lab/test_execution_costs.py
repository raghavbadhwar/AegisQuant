from __future__ import annotations

from pathlib import Path

import pytest

from aegis.fund.ledger import SQLiteRunLedger
from aegis.research_lab.execution_costs import ExecutionCostStudy
from apps.execution_cost_study import main


def test_cost_study_recomputes_and_persists_both_fill_paths(tmp_path: Path) -> None:
    destination = tmp_path / "comparison"
    main(["--out", str(destination), "--end", "2024-01-31"])
    report = ExecutionCostStudy.model_validate_json((destination / "receipt.json").read_bytes())
    assert report.dataset_kind == "illustrative"
    assert report.stress.fund_hash != report.base.fund_hash
    assert report.stress.commission_bps == 2 * report.base.commission_bps
    assert report.stress.slippage_bps == 2 * report.base.slippage_bps
    assert report.stress.benchmark_return == report.base.benchmark_return
    assert report.stress.total_cost > report.base.total_cost > 0

    first_fill_prices: list[float] = []
    for scenario in (report.base, report.stress):
        ledger = SQLiteRunLedger(destination / f"{scenario.name}.sqlite")
        assert tuple(ledger.list_run_ids()) == scenario.run_ids
        records = tuple(ledger.get(run_id) for run_id in scenario.run_ids)
        assert tuple(record.digest() for record in records) == scenario.cycle_hashes
        fills = tuple(fill for record in records for fill in record.fills)
        assert len(fills) == scenario.fill_count
        assert sum(fill.fee + fill.slippage for fill in fills) == pytest.approx(scenario.total_cost)
        assert scenario.arithmetic_excess_return == pytest.approx(
            scenario.total_return - scenario.benchmark_return
        )
        opening = records[0].opening_execution
        assert opening is not None and opening.eligible_at is not None
        assert records[0].fills[0].filled_at == opening.eligible_at
        first_fill_prices.append(records[0].fills[0].price)
    assert first_fill_prices[1] != first_fill_prices[0]
