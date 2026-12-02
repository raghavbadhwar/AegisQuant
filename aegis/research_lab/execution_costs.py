"""Compare actual paper fills under two cost policies on sealed illustrative data."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat

from aegis.contracts import RiskPolicy, canonical_sha256
from aegis.contracts._base import normalize_ticker
from aegis.contracts.quant import FrozenContractModel, HashedContractModel, Sha256
from aegis.data import FixtureDataClient
from aegis.fund.backtest import BacktestResult, backtest_fund
from aegis.fund.ledger import SQLiteRunLedger
from aegis.fund.spec import FundSpec
from aegis.quant_research.hashing import build_hashed


class CostScenarioResult(FrozenContractModel):
    name: Literal["base", "stress"]
    multiplier: Annotated[FiniteFloat, Field(ge=1.0)]
    fund_hash: Sha256
    commission_bps: FiniteFloat
    slippage_bps: FiniteFloat
    backtest_hash: Sha256
    run_ids: tuple[Annotated[str, Field(min_length=1)], ...]
    cycle_hashes: tuple[Sha256, ...]
    fill_count: Annotated[int, Field(ge=0)]
    total_cost: FiniteFloat
    gross_executed_turnover: FiniteFloat
    max_drawdown: FiniteFloat
    total_return: FiniteFloat
    benchmark_return: FiniteFloat
    arithmetic_excess_return: FiniteFloat


class ExecutionCostStudy(HashedContractModel):
    method_version: Literal["aegis-execution-cost-study-v1"] = "aegis-execution-cost-study-v1"
    dataset_kind: Literal["illustrative"] = "illustrative"
    dataset_hash: Sha256
    decision_grid_hash: Sha256
    code_revision: str
    code_tree_hash: Sha256
    environment_lock_hash: Sha256
    benchmark: str
    universe: tuple[str, ...]
    start: date
    end: date
    capital: FiniteFloat
    base: CostScenarioResult
    stress: CostScenarioResult
    excess_return_sign_flip: bool


def _decision_grid(backtest: BacktestResult) -> str:
    """Bind the abstract comparison to the actual shared input decisions and benchmark grid."""
    setup = backtest.records[0].reproducibility
    for record in backtest.records:
        manifest = record.reproducibility
        if (
            manifest.code_revision != setup.code_revision
            or manifest.code_tree_hash != setup.code_tree_hash
            or manifest.environment_lock_hash != setup.environment_lock_hash
            or manifest.dataset_hash != setup.dataset_hash
        ):
            raise ValueError("engine or data changed during cost study execution")
        if record.opening_execution is None:
            raise ValueError("cost study requires next-eligible paper execution receipts")
    return canonical_sha256(
        {
            "code_revision": setup.code_revision,
            "code_tree_hash": setup.code_tree_hash,
            "environment_lock_hash": setup.environment_lock_hash,
            "dataset_hash": setup.dataset_hash,
            "benchmark_nav": backtest.benchmark_nav,
            "cases": tuple(record.case for record in backtest.records),
            "snapshot_hashes": tuple(record.snapshot.content_hash for record in backtest.records),
            "dossier_hashes": tuple(record.dossier.content_hash for record in backtest.records),
        }
    )


def _scenario(
    result: BacktestResult,
    fund: FundSpec,
    name: Literal["base", "stress"],
    multiplier: float,
) -> CostScenarioResult:
    metrics = result.metrics
    return CostScenarioResult(
        name=name,
        multiplier=multiplier,
        fund_hash=canonical_sha256(fund),
        commission_bps=fund.risk.commission_bps,
        slippage_bps=fund.risk.slippage_bps,
        backtest_hash=result.digest(),
        run_ids=tuple(record.run_id for record in result.records),
        cycle_hashes=tuple(record.digest() for record in result.records),
        fill_count=sum(len(record.fills) for record in result.records),
        total_cost=metrics.total_cost,
        gross_executed_turnover=metrics.total_turnover,
        max_drawdown=metrics.max_drawdown,
        total_return=metrics.total_return,
        benchmark_return=metrics.benchmark_return,
        arithmetic_excess_return=metrics.total_return - metrics.benchmark_return,
    )


def execute_cost_study(
    fund: FundSpec,
    universe: Sequence[str],
    start: date,
    end: date,
    data: FixtureDataClient,
    *,
    base_ledger: SQLiteRunLedger,
    stress_ledger: SQLiteRunLedger,
    stress_multiplier: float = 2.0,
) -> ExecutionCostStudy:
    """Hold the decision policy fixed and re-execute both cost scenarios from initial capital."""
    if base_ledger.path == stress_ledger.path:
        raise ValueError("cost scenarios require separate ledgers")
    if base_ledger.list_run_ids() or stress_ledger.list_run_ids():
        raise ValueError("cost scenarios require fresh ledgers")
    if not math.isfinite(stress_multiplier) or stress_multiplier <= 1.0:
        raise ValueError("stress multiplier must be finite and greater than one")
    tickers = sorted({normalize_ticker(ticker) for ticker in universe})
    if not tickers:
        raise ValueError("cost study requires a ticker universe")
    stressed_risk = RiskPolicy.model_validate(
        fund.risk.model_dump()
        | {
            "commission_bps": fund.risk.commission_bps * stress_multiplier,
            "slippage_bps": fund.risk.slippage_bps * stress_multiplier,
        }
    )
    stressed_fund = fund.model_copy(update={"risk": stressed_risk})
    base = backtest_fund(fund, tickers, start, end, data, base_ledger)
    stress = backtest_fund(stressed_fund, tickers, start, end, data, stress_ledger)
    grid_hash = _decision_grid(base)
    if grid_hash != _decision_grid(stress):
        raise ValueError("cost scenarios do not share a frozen decision and benchmark grid")

    manifest = base.records[0].reproducibility
    base_result = _scenario(base, fund, "base", 1.0)
    stress_result = _scenario(stress, stressed_fund, "stress", stress_multiplier)
    return build_hashed(
        ExecutionCostStudy,
        dataset_hash=manifest.dataset_hash,
        decision_grid_hash=grid_hash,
        code_revision=manifest.code_revision,
        code_tree_hash=manifest.code_tree_hash,
        environment_lock_hash=manifest.environment_lock_hash,
        benchmark=fund.benchmark,
        universe=tuple(tickers),
        start=start,
        end=end,
        capital=fund.capital,
        base=base_result,
        stress=stress_result,
        excess_return_sign_flip=(
            base_result.arithmetic_excess_return > 0 > stress_result.arithmetic_excess_return
            or stress_result.arithmetic_excess_return > 0 > base_result.arithmetic_excess_return
        ),
    )
