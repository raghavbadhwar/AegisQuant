from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from aegis.data import FixtureDataClient
from aegis.fund.backtest import BacktestResult, backtest_fund
from aegis.fund.ledger import SQLiteRunLedger
from aegis.fund.spec import load_fund_spec
from aegis.reporting.attribution import AttributionError, attribute_backtest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def archived_result(tmp_path_factory: pytest.TempPathFactory) -> BacktestResult:
    path = tmp_path_factory.mktemp("attribution") / "archive.sqlite"
    ledger = SQLiteRunLedger(path)
    result = backtest_fund(
        load_fund_spec(ROOT / "configs/funds/demo-fund.yaml"),
        ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL"],
        date(2024, 1, 1),
        date(2024, 1, 31),
        FixtureDataClient(ROOT / "data/fixtures"),
        ledger,
    )
    reopened = SQLiteRunLedger(path)
    return result.model_copy(
        update={"records": tuple(reopened.get(run_id) for run_id in ledger.list_run_ids())}
    )


def test_archived_contributions_reconcile_fills_holdings_and_total_nav(
    archived_result: BacktestResult,
) -> None:
    report = attribute_backtest(archived_result)
    assert report.starting_nav == archived_result.records[0].equity_before
    assert report.ending_nav == archived_result.nav[-1]
    assert report.net_pnl == pytest.approx(report.ending_nav - report.starting_nav)
    assert sum(
        value.net_pnl for value in report.contributions
    ) + report.reconciliation_residual == pytest.approx(report.net_pnl)
    assert sum(period.net_pnl for period in report.periods) == pytest.approx(report.net_pnl)
    assert sum(period.reconciliation_residual for period in report.periods) == pytest.approx(
        report.reconciliation_residual
    )
    assert any(value.holding_pnl != 0.0 for value in report.contributions)

    all_fills = [fill for record in archived_result.records for fill in record.fills]
    assert all_fills
    assert sum(value.fees for value in report.contributions) == pytest.approx(
        sum(fill.fee for fill in all_fills)
    )
    for period, record in zip(report.periods, archived_result.records, strict=True):
        assert period.receipt_digest == record.digest()
        assert period.run_id == record.run_id
        assert abs(period.reconciliation_residual) <= 0.02
        assert period.net_pnl == pytest.approx(period.ending_nav - period.starting_nav)
        for value in period.contributions:
            signed = sum(
                (1 if fill.side == "buy" else -1)
                * fill.quantity
                * (record.marks[value.ticker] - fill.price)
                for fill in record.fills
                if fill.ticker == value.ticker
            )
            assert value.execution_pnl == pytest.approx(signed)


def test_attribution_rejects_broken_cash_continuity(archived_result: BacktestResult) -> None:
    first, second, *remaining = archived_result.records
    altered = second.model_copy(update={"cash_before": second.cash_before + 1.0})
    invalid = archived_result.model_copy(update={"records": (first, altered, *remaining)})
    with pytest.raises(AttributionError, match="opening cash breaks continuity"):
        attribute_backtest(invalid)


def test_attribution_rejects_fill_without_matching_order(archived_result: BacktestResult) -> None:
    index = next(index for index, record in enumerate(archived_result.records) if record.fills)
    records = list(archived_result.records)
    records[index] = records[index].model_copy(update={"orders": ()})
    invalid = archived_result.model_copy(update={"records": tuple(records)})
    with pytest.raises(AttributionError, match="unmatched or duplicate fill"):
        attribute_backtest(invalid)
