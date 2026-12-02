"""Pure target-weight to simulated-order construction."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_DOWN, Decimal
from typing import Literal, TypedDict

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from aegis.brokers import SimBroker
from aegis.brokers.simulated import estimated_execution_cost
from aegis.contracts import (
    Order,
    OrderSide,
    PortfolioProposal,
    ResearchCase,
    RiskPolicy,
    SimulationMode,
    canonical_sha256,
)
from aegis.data import DataIntegrityError
from aegis.risk import RiskEvaluation, evaluate_risk


class OpeningQuote(BaseModel):
    """A fixture opening observation, with no later session fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ticker: str
    session_date: date
    observed_at: AwareDatetime
    price: float = Field(gt=0, allow_inf_nan=False)
    dataset: str
    dataset_hash: str


@dataclass(frozen=True)
class OpeningSession:
    benchmark: OpeningQuote
    quotes: Mapping[str, OpeningQuote]


@dataclass(frozen=True)
class OpeningWindow:
    sessions: tuple[OpeningSession, ...]


class OpeningExecution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    policy: Literal["fixture-next-open-v1"] = "fixture-next-open-v1"
    decision_at: AwareDatetime
    mark_at: AwareDatetime
    eligible_at: AwareDatetime | None = None
    status: Literal[
        "filled", "partially_filled", "no_trade", "risk_denied", "missing_open", "no_later_session"
    ]
    opening_quotes: tuple[OpeningQuote, ...] = ()
    benchmark_quote: OpeningQuote | None = None
    missing_tickers: tuple[str, ...] = ()
    candidate_session_dates: tuple[date, ...] = ()
    equity_before_execution: float | None = None
    opening_risk: RiskEvaluation | None = None
    post_fill_risk: RiskEvaluation | None = None


@dataclass(frozen=True)
class OpeningPlan:
    marks: dict[str, float]
    trace: OpeningExecution
    equity: Decimal | None = None
    current_weights: Mapping[str, float] | None = None


class _OpeningTraceContext(TypedDict):
    decision_at: datetime
    mark_at: datetime
    opening_quotes: tuple[OpeningQuote, ...]
    benchmark_quote: OpeningQuote | None
    candidate_session_dates: tuple[date, ...]


def plan_opening_execution(
    window: OpeningWindow,
    *,
    case: ResearchCase,
    broker: SimBroker,
    policy: RiskPolicy,
    proposal: PortfolioProposal,
    decision_risk: RiskEvaluation,
    decision_marks: dict[str, float],
    sector_by_ticker: Mapping[str, str],
    strategy_allocations: Mapping[str, float],
    dataset_hash: str,
) -> OpeningPlan:
    """Select a later opening observation and assess risk before any orders are built."""
    if policy.allow_shorting:
        raise DataIntegrityError("the fixture next-opening policy is long-only")
    decision_at = max(case.as_of, case.created_at)
    held = broker.quantities()
    target = decision_risk.decision.final_weights
    hold = proposal.target_weights == (broker.weights(decision_marks) if held else {})
    wants_trade = decision_risk.decision.approved and not hold and bool(held or target)
    required = set(held) | (set(target) if wants_trade else set())
    eligible = tuple(
        session for session in window.sessions if session.benchmark.observed_at > decision_at
    )
    if tuple(sorted(eligible, key=lambda session: session.benchmark.observed_at)) != eligible:
        raise DataIntegrityError("opening sessions must be in chronological order")
    session = next((item for item in eligible if required <= item.quotes.keys()), None)
    mark_session = session or next(
        (item for item in eligible if held.keys() <= item.quotes.keys()), None
    )
    selected_tickers = required if session is not None else set(held)
    quotes = (
        tuple(mark_session.quotes[ticker] for ticker in sorted(selected_tickers))
        if mark_session is not None
        else ()
    )
    benchmark = mark_session.benchmark if mark_session is not None else None
    if benchmark is not None and (
        benchmark.dataset_hash != dataset_hash
        or any(
            quote.ticker != ticker
            or quote.observed_at != benchmark.observed_at
            or quote.session_date != benchmark.session_date
            or quote.dataset_hash != dataset_hash
            for ticker, quote in zip(sorted(selected_tickers), quotes, strict=True)
        )
    ):
        raise DataIntegrityError("opening observation does not match its dataset and session")
    marks = {quote.ticker: quote.price for quote in quotes} if mark_session else decision_marks
    mark_at = benchmark.observed_at if benchmark is not None else case.as_of
    trace_args: _OpeningTraceContext = {
        "decision_at": decision_at,
        "mark_at": mark_at,
        "opening_quotes": quotes,
        "benchmark_quote": benchmark,
        "candidate_session_dates": tuple(item.benchmark.session_date for item in eligible),
    }
    if not wants_trade:
        status: Literal["no_trade", "risk_denied"] = (
            "no_trade" if decision_risk.decision.approved else "risk_denied"
        )
        return OpeningPlan(marks, OpeningExecution(status=status, **trace_args))
    if session is None:
        missing = {ticker for item in eligible for ticker in required - item.quotes.keys()}
        trace = OpeningExecution(
            status="missing_open" if eligible else "no_later_session",
            missing_tickers=tuple(sorted(missing)),
            **trace_args,
        )
        return OpeningPlan(marks, trace)

    equity = broker.equity(marks)
    current = broker.weights(marks) if held else {}

    opening_risk = assess_opening_risk(
        proposal, target, current, policy, sector_by_ticker, strategy_allocations
    )
    trace = OpeningExecution(
        status="no_trade" if opening_risk.decision.approved else "risk_denied",
        eligible_at=mark_at,
        equity_before_execution=float(equity),
        opening_risk=opening_risk,
        **trace_args,
    )
    return OpeningPlan(marks, trace, equity, current)


def assess_opening_risk(
    proposal: PortfolioProposal,
    weights: dict[str, float],
    current: Mapping[str, float],
    policy: RiskPolicy,
    sector_by_ticker: Mapping[str, str],
    strategy_allocations: Mapping[str, float],
) -> RiskEvaluation:
    repriced = PortfolioProposal(
        as_of=proposal.as_of,
        target_weights=weights,
        cash_weight=max(0.0, 1.0 - sum(weights.values())),
        gross_exposure=sum(abs(weight) for weight in weights.values()),
        turnover=0.5
        * sum(
            abs(weights.get(ticker, 0.0) - current.get(ticker, 0.0))
            for ticker in sorted(weights.keys() | current.keys())
        ),
        input_hash=proposal.input_hash,
    )
    return evaluate_risk(repriced, policy, current, sector_by_ticker, strategy_allocations)


def build_orders(
    case_id: str,
    final_weights: Mapping[str, float],
    current_quantities: Mapping[str, int],
    marks: Mapping[str, float],
    equity: Decimal,
    created_at: datetime,
    execution_mode: SimulationMode,
    *,
    cost_policy: RiskPolicy | None = None,
) -> tuple[Order, ...]:
    """Build whole-share delta orders, sells first and then buys."""
    provisional = _orders_at_equity(
        case_id, final_weights, current_quantities, marks, equity, created_at, execution_mode
    )
    if cost_policy is None:
        return provisional
    capital_after_costs = max(
        Decimal(0), equity - estimated_execution_cost(provisional, cost_policy)
    )
    return _orders_at_equity(
        case_id,
        final_weights,
        current_quantities,
        marks,
        capital_after_costs,
        created_at,
        execution_mode,
    )


def _orders_at_equity(
    case_id: str,
    final_weights: Mapping[str, float],
    current_quantities: Mapping[str, int],
    marks: Mapping[str, float],
    equity: Decimal,
    created_at: datetime,
    execution_mode: SimulationMode,
) -> tuple[Order, ...]:
    sells: list[Order] = []
    buys: list[Order] = []
    for ticker in sorted(set(final_weights) | set(current_quantities)):
        if ticker not in marks:
            raise ValueError(f"missing mark for order construction: {ticker}")
        mark = Decimal(str(marks[ticker]))
        target_value = Decimal(str(final_weights.get(ticker, 0.0))) * equity
        target_quantity = int((target_value / mark).to_integral_value(rounding=ROUND_DOWN))
        delta = target_quantity - current_quantities.get(ticker, 0)
        if delta == 0:
            continue
        side: OrderSide = "buy" if delta > 0 else "sell"
        payload = {
            "case_id": case_id,
            "ticker": ticker,
            "side": side,
            "quantity": abs(delta),
            "reference_price": str(mark),
            "created_at": created_at.isoformat(),
            "execution_mode": execution_mode,
        }
        order = Order(
            order_id=canonical_sha256(payload)[:32],
            case_id=case_id,
            ticker=ticker,
            side=side,
            quantity=float(abs(delta)),
            reference_price=float(mark),
            created_at=created_at,
            execution_mode=execution_mode,
        )
        (buys if side == "buy" else sells).append(order)
    return tuple(sells + buys)
