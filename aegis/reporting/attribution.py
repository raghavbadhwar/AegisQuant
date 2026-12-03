"""Reporting-only P&L attribution from preserved cycle receipts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, ConfigDict

from aegis.contracts import Position
from aegis.fund.backtest import BacktestResult
from aegis.fund.ledger import CycleRecord

_CENT = Decimal("0.01")
_PRECISION = Decimal("0.000001")
_ZERO = Decimal(0)


class AttributionError(ValueError):
    """The supplied archive cannot substantiate a reconciled attribution."""


class TickerContribution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ticker: str
    holding_pnl: float
    execution_pnl: float
    fees: float
    net_pnl: float


class AttributionPeriod(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    receipt_digest: str
    mark_at: datetime
    starting_nav: float
    ending_nav: float
    net_pnl: float
    reconciliation_residual: float
    contributions: tuple[TickerContribution, ...]


class BacktestAttribution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    starting_nav: float
    ending_nav: float
    net_pnl: float
    reconciliation_residual: float
    contributions: tuple[TickerContribution, ...]
    periods: tuple[AttributionPeriod, ...]


@dataclass
class _Contribution:
    holding_pnl: Decimal = _ZERO
    execution_pnl: Decimal = _ZERO
    fees: Decimal = _ZERO

    @property
    def net_pnl(self) -> Decimal:
        return self.holding_pnl + self.execution_pnl - self.fees

    def project(self, ticker: str) -> TickerContribution:
        return TickerContribution(
            ticker=ticker,
            holding_pnl=float(self.holding_pnl),
            execution_pnl=float(self.execution_pnl),
            fees=float(self.fees),
            net_pnl=float(self.net_pnl),
        )


def _d(value: float) -> Decimal:
    number = Decimal(str(value))
    if not number.is_finite():
        raise AttributionError("non-finite value in cycle receipt")
    return number


def _mark(record: CycleRecord, ticker: str) -> Decimal:
    try:
        mark = _d(record.marks[ticker])
    except KeyError as exc:
        raise AttributionError(f"cycle {record.run_id} lacks a mark for {ticker}") from exc
    if mark <= 0:
        raise AttributionError(f"cycle {record.run_id} has an invalid mark for {ticker}")
    return mark


def _mark_at(record: CycleRecord) -> datetime:
    return record.opening_execution.mark_at if record.opening_execution else record.case.created_at


def _value_matches(actual: Decimal, expected: Decimal) -> bool:
    return abs(actual - expected) <= _PRECISION


def _nav_matches(actual: float, unrounded_value: Decimal) -> bool:
    return abs(_d(actual) - unrounded_value) <= _CENT / 2 + _PRECISION


def _attribute_period(
    record: CycleRecord, prior_positions: dict[str, Position], prior_cash: Decimal
) -> tuple[dict[str, _Contribution], dict[str, Position]]:
    if not _value_matches(_d(record.cash_before), prior_cash):
        raise AttributionError(f"cycle {record.run_id} opening cash breaks continuity")

    contributions: dict[str, _Contribution] = {}
    expected_quantities = {
        ticker: _d(position.quantity) for ticker, position in prior_positions.items()
    }
    decision_marks = {bar.ticker: _d(bar.close) for bar in record.snapshot.bars}
    if not prior_positions.keys() <= decision_marks.keys():
        raise AttributionError(f"cycle {record.run_id} lacks decision marks for opening holdings")
    decision_nav = prior_cash
    execution_nav = prior_cash
    for ticker, position in prior_positions.items():
        quantity = expected_quantities[ticker]
        mark = _mark(record, ticker)
        decision_nav += quantity * decision_marks[ticker]
        execution_nav += quantity * mark
        contributions[ticker] = _Contribution(
            holding_pnl=quantity * (mark - _d(position.market_price)),
        )
    if not _nav_matches(record.equity_before, decision_nav):
        raise AttributionError(f"cycle {record.run_id} decision NAV does not reconcile")
    trace = record.opening_execution
    if (
        trace is not None
        and trace.equity_before_execution is not None
        and not _nav_matches(trace.equity_before_execution, execution_nav)
    ):
        raise AttributionError(f"cycle {record.run_id} execution NAV does not reconcile")

    orders = {order.order_id: order for order in record.orders}
    if len(orders) != len(record.orders):
        raise AttributionError(f"cycle {record.run_id} contains duplicate orders")
    filled_quantities: dict[str, Decimal] = {}
    fill_ids: set[str] = set()
    expected_cash = prior_cash
    for fill in record.fills:
        order = orders.get(fill.order_id)
        if (
            order is None
            or order.ticker != fill.ticker
            or order.side != fill.side
            or order.execution_mode != fill.execution_mode
            or fill.fill_id in fill_ids
        ):
            raise AttributionError(f"cycle {record.run_id} has an unmatched or duplicate fill")
        fill_ids.add(fill.fill_id)
        quantity = _d(fill.quantity)
        accumulated = filled_quantities.get(order.order_id, _ZERO) + quantity
        if accumulated > _d(order.quantity):
            raise AttributionError(f"cycle {record.run_id} fills more than the order quantity")
        filled_quantities[order.order_id] = accumulated
        signed_quantity = quantity if fill.side == "buy" else -quantity
        ticker, price, fee = fill.ticker, _d(fill.price), _d(fill.fee)
        component = contributions.setdefault(ticker, _Contribution())
        component.execution_pnl += signed_quantity * (_mark(record, ticker) - price)
        component.fees += fee
        expected_cash -= signed_quantity * price + fee
        expected_quantities[ticker] = expected_quantities.get(ticker, _ZERO) + signed_quantity

    if not _value_matches(
        _d(record.cash_after), expected_cash.quantize(_CENT, rounding=ROUND_HALF_UP)
    ):
        raise AttributionError(f"cycle {record.run_id} closing cash does not reconcile")
    positions = {position.ticker: position for position in record.positions}
    actual_quantities = {ticker: _d(position.quantity) for ticker, position in positions.items()}
    if len(positions) != len(record.positions) or actual_quantities != {
        ticker: quantity for ticker, quantity in expected_quantities.items() if quantity != 0
    }:
        raise AttributionError(f"cycle {record.run_id} closing quantities do not reconcile")
    equity = _d(record.cash_after)
    for ticker, position in positions.items():
        mark = _mark(record, ticker)
        market_value = actual_quantities[ticker] * mark
        if not _value_matches(_d(position.market_price), mark) or not _value_matches(
            _d(position.market_value), market_value
        ):
            raise AttributionError(f"cycle {record.run_id} position valuation does not reconcile")
        equity += market_value
    if not _nav_matches(record.nav_after, equity):
        raise AttributionError(f"cycle {record.run_id} closing NAV does not reconcile")
    return contributions, positions


def attribute_backtest(result: BacktestResult) -> BacktestAttribution:
    """Reconcile archived holdings, fills and fees from an initially cash-only backtest.

    Holding P&L values the opening inventory at the next recorded mark. Execution
    P&L marks net traded shares from their actual fill prices, including slippage.
    The residual exposes cent rounding in the broker cash and marked NAV.
    """
    records = result.records
    if not records or result.nav != tuple(record.nav_after for record in records):
        raise AttributionError("backtest NAV series does not match its cycle receipts")
    if len(records) != result.metrics.cycles or len({record.run_id for record in records}) != len(
        records
    ):
        raise AttributionError("backtest cycle count or identities do not reconcile")
    first = records[0]
    starting_nav = _d(first.equity_before)
    if not _value_matches(starting_nav, _d(first.cash_before)):
        raise AttributionError("a backtest attribution requires a cash-only opening book")

    periods: list[AttributionPeriod] = []
    totals: dict[str, _Contribution] = {}
    prior_nav, prior_cash = starting_nav, _d(first.cash_before)
    prior_mark_at: datetime | None = None
    prior_positions: dict[str, Position] = {}
    for record in records:
        marked_at = _mark_at(record)
        if (
            record.case.mode != "historical"
            or (prior_mark_at is not None and marked_at <= prior_mark_at)
            or record.fund != first.fund
            or record.reproducibility.dataset_hash != first.reproducibility.dataset_hash
        ):
            raise AttributionError("cycle receipts do not form one chronological historical book")
        contributions, prior_positions = _attribute_period(record, prior_positions, prior_cash)
        closing_nav = _d(record.nav_after)
        pnl = closing_nav - prior_nav
        residual = pnl - sum((value.net_pnl for value in contributions.values()), _ZERO)
        if abs(residual) > 2 * _CENT + _PRECISION:
            raise AttributionError(f"cycle {record.run_id} attribution exceeds rounding tolerance")
        for ticker, component in contributions.items():
            total = totals.setdefault(ticker, _Contribution())
            total.holding_pnl += component.holding_pnl
            total.execution_pnl += component.execution_pnl
            total.fees += component.fees
        periods.append(
            AttributionPeriod(
                run_id=record.run_id,
                receipt_digest=record.digest(),
                mark_at=marked_at,
                starting_nav=float(prior_nav),
                ending_nav=record.nav_after,
                net_pnl=float(pnl),
                reconciliation_residual=float(residual),
                contributions=tuple(
                    contributions[ticker].project(ticker) for ticker in sorted(contributions)
                ),
            )
        )
        prior_nav, prior_cash, prior_mark_at = closing_nav, _d(record.cash_after), marked_at

    net_pnl = prior_nav - starting_nav
    residual = net_pnl - sum((value.net_pnl for value in totals.values()), _ZERO)
    return BacktestAttribution(
        starting_nav=float(starting_nav),
        ending_nav=float(prior_nav),
        net_pnl=float(net_pnl),
        reconciliation_residual=float(residual),
        contributions=tuple(totals[ticker].project(ticker) for ticker in sorted(totals)),
        periods=tuple(periods),
    )
