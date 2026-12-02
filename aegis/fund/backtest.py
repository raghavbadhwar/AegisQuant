"""Historical backtest that loops through the exact same run_cycle path."""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import numpy as np
from pydantic import BaseModel, ConfigDict

from aegis.brokers import SimBroker
from aegis.contracts import FundMandate, ResearchCase, canonical_json, canonical_sha256
from aegis.data import DataClient, DataIntegrityError, FixtureDataClient, PriceBar
from aegis.fund.execution import OpeningQuote, OpeningSession, OpeningWindow
from aegis.fund.ledger import CycleRecord, SQLiteRunLedger
from aegis.fund.models import ForecastProvider
from aegis.fund.run_cycle import run_cycle
from aegis.fund.spec import FundConfiguration
from aegis.quant import DeterministicCompositeProvider


class BacktestMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    total_return: float
    cagr: float
    sharpe: float
    sortino: float
    max_drawdown: float
    benchmark_return: float
    total_turnover: float
    total_cost: float
    cycles: int


class BacktestResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = "aegis-backtest-v2"
    fund_name: str
    universe: tuple[str, ...]
    start: date
    end: date
    rebalance: str
    records: tuple[CycleRecord, ...]
    nav: tuple[float, ...]
    benchmark_nav: tuple[float, ...]
    metrics: BacktestMetrics

    def canonical(self) -> str:
        return canonical_json(self)

    def digest(self) -> str:
        return canonical_sha256(self)


def _rebalance_bars(bars: tuple[PriceBar, ...], cadence: str) -> list[PriceBar]:
    if cadence == "daily":
        return list(bars)
    grouped: dict[tuple[int, int] | tuple[int], PriceBar] = {}
    for bar in bars:
        day = date.fromisoformat(bar.date)
        key: tuple[int, int] | tuple[int]
        if cadence == "weekly":
            iso = day.isocalendar()
            key = (iso.year, iso.week)
        elif cadence == "monthly":
            key = (day.year * 100 + day.month,)
        else:
            raise ValueError(f"unsupported rebalance cadence: {cadence}")
        grouped[key] = bar
    return list(grouped.values())


def _metrics(
    nav: list[float], benchmark_nav: list[float], records: list[CycleRecord]
) -> BacktestMetrics:
    if not nav:
        raise ValueError("backtest produced no cycles")
    initial_equity = records[0].equity_before
    total_return = nav[-1] / initial_equity - 1.0
    benchmark_return = benchmark_nav[-1] / initial_equity - 1.0
    elapsed_days = max((records[-1].case.as_of - records[0].case.as_of).days, 1)
    years = elapsed_days / 365.25
    cagr = (nav[-1] / initial_equity) ** (1.0 / years) - 1.0 if len(nav) > 1 else 0.0
    levels = np.asarray([initial_equity, *nav], dtype=float)
    returns = np.diff(levels) / levels[:-1]
    if len(returns) > 1 and float(np.std(returns, ddof=1)) > 0:
        periods = 252 if records[0].fund.rebalance == "daily" else 52
        if records[0].fund.rebalance == "monthly":
            periods = 12
        sharpe = float(np.mean(returns) / np.std(returns, ddof=1) * math.sqrt(periods))
        downside = returns[returns < 0]
        sortino = (
            float(np.mean(returns) / np.std(downside, ddof=1) * math.sqrt(periods))
            if len(downside) > 1 and float(np.std(downside, ddof=1)) > 0
            else 0.0
        )
    else:
        sharpe = 0.0
        sortino = 0.0
    running_peak = initial_equity
    max_drawdown = 0.0
    for value in nav:
        running_peak = max(running_peak, value)
        max_drawdown = max(max_drawdown, (running_peak - value) / running_peak)
    total_cost = sum(fill.fee + fill.slippage for record in records for fill in record.fills)
    return BacktestMetrics(
        total_return=total_return,
        cagr=cagr,
        sharpe=sharpe,
        sortino=sortino,
        max_drawdown=max_drawdown,
        benchmark_return=benchmark_return,
        total_turnover=sum(
            sum(fill.price * fill.quantity for fill in record.fills)
            / (
                record.opening_execution.equity_before_execution or record.equity_before
                if record.opening_execution is not None
                else record.equity_before
            )
            for record in records
        ),
        total_cost=total_cost,
        cycles=len(records),
    )


_US_EQUITY_TIMEZONE = ZoneInfo("America/New_York")


def _opening_quote(bar: PriceBar, dataset_hash: str) -> OpeningQuote:
    day = date.fromisoformat(bar.date)
    observed_at = datetime.combine(day, time(9, 30), tzinfo=_US_EQUITY_TIMEZONE).astimezone(UTC)
    if bar.available_at <= observed_at:
        raise DataIntegrityError("a completed fixture bar must become available after its open")
    return OpeningQuote(
        ticker=bar.ticker,
        session_date=day,
        observed_at=observed_at,
        price=bar.open,
        dataset=bar.dataset,
        dataset_hash=dataset_hash,
    )


def _opening_sessions(
    data_client: DataClient,
    benchmark_bars: tuple[PriceBar, ...],
    universe: list[str],
    start: datetime,
    end: datetime,
) -> tuple[OpeningSession, ...]:
    """Use the sealed benchmark's observed dates as the modeled session calendar."""
    benchmark = {bar.date: _opening_quote(bar, data_client.dataset_hash) for bar in benchmark_bars}
    quotes: dict[str, dict[str, OpeningQuote]] = {day: {} for day in benchmark}
    for ticker in sorted({name.strip().upper() for name in universe}):
        for bar in data_client.price_history(ticker, start, end, as_of=end):
            if bar.date in quotes:
                quotes[bar.date][ticker] = _opening_quote(bar, data_client.dataset_hash)
    return tuple(OpeningSession(benchmark[day], quotes[day]) for day in sorted(benchmark))


def backtest_fund(
    fund: FundConfiguration,
    universe: list[str],
    start: date,
    end: date,
    data_client: DataClient,
    ledger: SQLiteRunLedger,
    forecast_provider: ForecastProvider | None = None,
) -> BacktestResult:
    """Run historical research cycles with one persistent simulated broker.

    Institutional mandates must supply an explicitly sealed local historical
    provider.  Falling back to a composite provider would silently bypass the
    multi-strategy, quant-bundle and master-portfolio authorities.
    """
    if start > end:
        raise ValueError("backtest start must not be after end")
    if type(data_client) is not FixtureDataClient or data_client.network_enabled:
        raise RuntimeError("unsealed data provider forbidden in historical mode")
    start_dt = datetime.combine(start, time.min, tzinfo=UTC)
    end_dt = datetime.combine(end, time.max, tzinfo=UTC)
    benchmark_bars = data_client.price_history(fund.benchmark, start_dt, end_dt, as_of=end_dt)
    grid = _rebalance_bars(benchmark_bars, fund.rebalance)
    if not grid:
        raise DataIntegrityError("benchmark produced no historical trading grid")

    capital = float(fund.capital)
    fund_name = fund.display_name if isinstance(fund, FundMandate) else fund.name
    broker = SimBroker(capital)
    if forecast_provider is None:
        if isinstance(fund, FundMandate):
            raise DataIntegrityError(
                "institutional backtest requires a sealed local historical forecast provider"
            )
        provider: ForecastProvider = DeterministicCompositeProvider(data_client)
    else:
        provider = forecast_provider
    sessions = _opening_sessions(data_client, benchmark_bars, universe, start_dt, end_dt)
    opening_times = tuple(session.benchmark.observed_at for session in sessions)
    records: list[CycleRecord] = []
    benchmark_nav: list[float] = []
    initial_benchmark = grid[0].close
    for index, bar in enumerate(grid):
        as_of = bar.available_at
        case = ResearchCase(
            case_id=f"backtest-{fund_name}-{as_of:%Y%m%d}",
            tickers=universe,
            as_of=as_of,
            horizon_days=20,
            mode="historical",
            research_question="Run the deterministic historical composite.",
            created_at=as_of,
        )
        period_end = grid[index + 1].available_at if index + 1 < len(grid) else end_dt
        window = OpeningWindow(
            sessions[bisect_right(opening_times, as_of) : bisect_right(opening_times, period_end)]
        )
        record = run_cycle(fund, case, broker, data_client, provider, ledger, opening_window=window)
        records.append(record)
        opening = record.opening_execution
        benchmark_price = (
            opening.benchmark_quote.price
            if opening is not None and opening.benchmark_quote is not None
            else bar.close
        )
        benchmark_nav.append(capital * benchmark_price / initial_benchmark)

    nav = [record.nav_after for record in records]
    return BacktestResult(
        fund_name=fund_name,
        universe=tuple(sorted(set(universe))),
        start=start,
        end=end,
        rebalance=fund.rebalance,
        records=tuple(records),
        nav=tuple(nav),
        benchmark_nav=tuple(benchmark_nav),
        metrics=_metrics(nav, benchmark_nav, records),
    )
