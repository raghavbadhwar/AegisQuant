from __future__ import annotations

import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest

from aegis.contracts import AlphaForecast, ResearchCase
from aegis.data import FixtureDataClient, MarketSnapshot
from aegis.fund.backtest import BacktestResult, backtest_fund
from aegis.fund.ledger import SQLiteRunLedger
from aegis.fund.spec import load_fund_spec
from aegis.quant import DeterministicCompositeProvider

ROOT = Path(__file__).resolve().parents[2]
THURSDAY = date(2024, 2, 15)
FRIDAY = date(2024, 2, 16)
TUESDAY = date(2024, 2, 20)
WEDNESDAY = date(2024, 2, 21)


def _client(tmp_path: Path, bars: dict[str, list[tuple[date, float, float]]]) -> FixtureDataClient:
    for name in ("fundamentals.parquet", "earnings.parquet"):
        shutil.copyfile(ROOT / "data/fixtures" / name, tmp_path / name)
    dates = sorted({day for prices in bars.values() for day, _, _ in prices})
    rows = []
    for ticker, prices in {**bars, "SPY": [(day, 400.0, 400.0) for day in dates]}.items():
        for day, opening, close in prices:
            rows.append(
                {
                    "ticker": ticker,
                    "date": day.isoformat(),
                    "available_at": datetime(day.year, day.month, day.day, 23, 5, tzinfo=UTC),
                    "open": opening,
                    "high": max(opening, close) * 10,
                    "low": min(opening, close) / 10,
                    "close": close,
                    "volume": 0,
                    "dataset": "synthetic-open-test",
                }
            )
    pd.DataFrame(rows).to_parquet(tmp_path / "prices.parquet")
    return FixtureDataClient(tmp_path)


@pytest.fixture
def forecast_cutoffs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[datetime, dict[str, float]]]:
    observations: list[tuple[datetime, dict[str, float]]] = []

    def fixture_forecasts(
        self: DeterministicCompositeProvider, case: ResearchCase, snapshot: MarketSnapshot
    ) -> tuple[AlphaForecast, ...]:
        assert all(bar.available_at <= case.as_of for bar in snapshot.bars)
        observations.append((case.as_of, {bar.ticker: bar.close for bar in snapshot.bars}))
        return tuple(
            AlphaForecast(
                forecast_id=f"{case.case_id}-{ticker}",
                model_name="local-test",
                ticker=ticker,
                as_of=case.as_of,
                horizon_days=case.horizon_days,
                expected_excess_return=0.0
                if ticker == "MSFT" and case.as_of.date() == THURSDAY
                else 0.1,
                expected_volatility=0.1,
                probability_positive=0.7,
                confidence=0.9,
                uncertainty=0.1,
                thesis="Synthetic acceptance-case forecast.",
                evidence_ids=[self._evidence_id(case, ticker)],
            )
            for ticker in sorted(case.tickers)
        )

    monkeypatch.setattr(DeterministicCompositeProvider, "_forecast_batch", fixture_forecasts)
    return observations


def _run(
    client: FixtureDataClient,
    ledger: SQLiteRunLedger,
    start: date,
    end: date,
    *,
    tickers: list[str] | None = None,
    cadence: str = "daily",
    block_risk: bool = False,
) -> BacktestResult:
    fund = load_fund_spec(ROOT / "configs/funds/demo-fund.yaml")
    risk = (
        fund.risk.model_copy(update={"maximum_single_strategy_pct": 0.1})
        if block_risk
        else fund.risk
    )
    return backtest_fund(
        fund.model_copy(update={"rebalance": cadence, "risk": risk}),
        tickers or ["AAPL"],
        start,
        end,
        client,
        ledger,
    )


def test_new_position_earns_no_preopening_gap_and_duplicate_is_idempotent(
    tmp_path: Path, forecast_cutoffs: list[tuple[datetime, dict[str, float]]]
) -> None:
    client = _client(tmp_path, {"AAPL": [(FRIDAY, 100.0, 100.0), (TUESDAY, 110.0, 110.0)]})
    ledger = SQLiteRunLedger(tmp_path / "runs.sqlite")
    result = _run(client, ledger, FRIDAY, TUESDAY)
    opening, final = result.records
    trace = opening.opening_execution
    assert trace is not None and trace.status == "filled"
    assert trace.decision_at == datetime(2024, 2, 16, 23, 5, tzinfo=UTC)
    assert trace.eligible_at == trace.mark_at == datetime(2024, 2, 20, 14, 30, tzinfo=UTC)
    assert trace.opening_quotes[0].dataset_hash == client.dataset_hash
    assert trace.opening_quotes[0].price == 110.0
    assert trace.candidate_session_dates == (TUESDAY,)
    assert forecast_cutoffs[0][1] == {"AAPL": 100.0}
    (fill,) = opening.fills
    assert fill.filled_at == trace.eligible_at
    assert opening.orders[0].reference_price == 110.0
    assert opening.positions[0].market_price == 110.0
    costs = fill.fee + fill.slippage
    assert opening.nav_after == pytest.approx(opening.equity_before - costs, abs=0.01)
    assert opening.cash_after == pytest.approx(
        opening.cash_before - fill.quantity * fill.price - fill.fee, abs=0.01
    )
    assert final.opening_execution is not None
    assert final.opening_execution.status == "no_later_session"
    assert not final.fills
    assert result.metrics.total_return == pytest.approx(-costs / opening.equity_before, abs=1e-7)
    assert result.metrics.max_drawdown > 0
    assert result.metrics.total_turnover == pytest.approx(fill.quantity * fill.price / 100_000)
    retry = _run(client, ledger, FRIDAY, TUESDAY)
    assert retry.canonical() == result.canonical()
    assert ledger.list_run_ids() == [opening.run_id, final.run_id]
    assert ledger.get(opening.run_id).canonical() == opening.canonical()


def test_a_preexisting_holding_earns_gap_and_new_holding_only_incurs_cost(
    tmp_path: Path, forecast_cutoffs: list[tuple[datetime, dict[str, float]]]
) -> None:
    bars = [(THURSDAY, 100.0, 100.0), (FRIDAY, 100.0, 100.0), (TUESDAY, 110.0, 110.0)]
    client = _client(tmp_path, {"AAPL": bars, "MSFT": bars})
    result = _run(
        client,
        SQLiteRunLedger(tmp_path / "runs.sqlite"),
        THURSDAY,
        TUESDAY,
        tickers=["AAPL", "MSFT"],
    )
    first, gap, _ = result.records
    assert {item.ticker for item in first.positions} == {"AAPL"}
    assert forecast_cutoffs[1][1] == {"AAPL": 100.0, "MSFT": 100.0}
    assert any(fill.ticker == "MSFT" for fill in gap.fills)
    gap_gain = first.positions[0].quantity * 10.0
    costs = sum(fill.fee + fill.slippage for fill in gap.fills)
    assert gap.opening_execution is not None
    assert gap.opening_execution.equity_before_execution == pytest.approx(
        first.nav_after + gap_gain
    )
    assert gap.nav_after == pytest.approx(first.nav_after + gap_gain - costs, abs=0.02)
    assert gap.nav_after == pytest.approx(
        gap.cash_after + sum(p.market_value for p in gap.positions), abs=0.01
    )


def test_missing_open_defers_pending_basket_until_next_eligible_session(
    tmp_path: Path, forecast_cutoffs: list[tuple[datetime, dict[str, float]]]
) -> None:
    client = _client(
        tmp_path,
        {
            "AAPL": [(FRIDAY, 100.0, 100.0), (WEDNESDAY, 115.0, 115.0)],
            "MSFT": [(TUESDAY, 110.0, 110.0)],
        },
    )
    ledger = SQLiteRunLedger(tmp_path / "runs.sqlite")
    daily = _run(client, ledger, FRIDAY, WEDNESDAY)
    missed = daily.records[0]
    assert missed.opening_execution is not None
    assert missed.opening_execution.status == "missing_open"
    assert missed.opening_execution.missing_tickers == ("AAPL",)
    assert not missed.fills
    assert forecast_cutoffs[0][1] == {"AAPL": 100.0}

    weekly = _run(client, ledger, FRIDAY, WEDNESDAY, cadence="weekly")
    filled = weekly.records[0]
    trace = filled.opening_execution
    assert trace is not None and trace.status == "filled"
    assert trace.candidate_session_dates == (TUESDAY, WEDNESDAY)
    assert filled.orders[0].reference_price == 115.0
    assert filled.fills[0].filled_at == datetime(2024, 2, 21, 14, 30, tzinfo=UTC)


def test_denied_proposal_has_zero_realized_turnover(
    tmp_path: Path, forecast_cutoffs: list[tuple[datetime, dict[str, float]]]
) -> None:
    client = _client(tmp_path, {"AAPL": [(FRIDAY, 100.0, 100.0), (TUESDAY, 110.0, 110.0)]})
    result = _run(
        client, SQLiteRunLedger(tmp_path / "runs.sqlite"), FRIDAY, TUESDAY, block_risk=True
    )
    first = result.records[0]
    assert first.portfolio.turnover > 0
    assert first.opening_execution is not None and first.opening_execution.status == "risk_denied"
    assert not first.orders and not first.fills
    assert result.metrics.total_turnover == 0
    assert result.metrics.total_return == 0
    assert len(forecast_cutoffs) == 2
