"""Comparable as-filed changes for three consolidated company metrics."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from typing import Literal

from aegis.contracts import FilingFact

Metric = Literal["gross_margin_pct", "inventory_balance", "net_trade_receivables"]
FiscalPeriod = Literal["Q1", "Q2", "Q3", "Q4", "FY"]
_FISCAL_QUARTERS = frozenset({"Q1", "Q2", "Q3", "Q4"})
_ANNUAL_FORMS = frozenset({"10-K", "10-K/A"})
_SUPPORTED_FORMS = _ANNUAL_FORMS | {"10-Q", "10-Q/A"}
TRADE_NOTE_CONCEPT = "ContractWithCustomerReceivableAfterAllowanceForCreditLossCurrent"
TRADE_NOTE_LABEL = (
    "Current dealer and end-user trade receivable balance (including wholesale inventory financing)"
)
_CONCEPTS: dict[str, str] = {
    "GrossProfit": "gross_profit",
    "Revenues": "net_sales",
    "SalesRevenueNet": "net_sales",
    "RevenueFromContractWithCustomerExcludingAssessedTax": "net_sales",
    "InventoryNet": "inventory",
    "AccountsReceivableNetCurrent": "receivables",
    TRADE_NOTE_CONCEPT: "receivables",
}
_INPUTS = {
    "gross_margin_pct": ("gross_profit", "net_sales"),
    "inventory_balance": ("inventory",),
    "net_trade_receivables": ("receivables",),
}


@dataclass(frozen=True)
class ContextFact:
    """An existing source-linked fact plus identity resolved by the filing parser."""

    fact: FilingFact
    issuer_id: str
    dimensions: tuple[tuple[str, str], ...] | None
    fiscal_year_start: date | None = None
    verified_trade_note_scope: bool = False


@dataclass(frozen=True)
class Observation:
    issuer_id: str
    fiscal_year: int
    fiscal_quarter: str
    start: date | None
    end: date
    value: Decimal
    value_unit: str
    denomination: str
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class MetricChange:
    metric: Metric
    as_of: datetime
    status: Literal["compared", "abstained"]
    reason: str | None = None
    previous: Observation | None = None
    current: Observation | None = None
    delta: Decimal | None = None
    delta_unit: str | None = None


class _Unsupported(ValueError):
    """A safe comparison cannot be made from the supplied source cells."""


def _annual_window(start: date | None, end: date) -> bool:
    return start is not None and 364 <= (end - start).days + 1 <= 371


def _observation(metric: Metric, packet: Sequence[ContextFact], cutoff: datetime) -> Observation:
    expected = _INPUTS[metric]
    chosen: dict[str, ContextFact] = {}
    for cell in packet:
        f = cell.fact
        if max(f.accepted_at, f.available_at) > cutoff:
            raise _Unsupported("input_after_cutoff")
        if f.period_end > f.accepted_at.date():
            raise _Unsupported("filing_precedes_period_end")
        if cell.dimensions != () or not cell.issuer_id.strip():
            raise _Unsupported("unverified_consolidated_context")
        if f.statement_scope != "continuing_operations" or f.is_one_time:
            raise _Unsupported("unsupported_accounting_scope")
        if f.form not in _SUPPORTED_FORMS:
            raise _Unsupported("unsupported_form")
        if f.fiscal_period == "FY":
            if f.form not in _ANNUAL_FORMS or not _annual_window(
                cell.fiscal_year_start, f.period_end
            ):
                raise _Unsupported("fiscal_year_window_unavailable")
        elif f.fiscal_period not in _FISCAL_QUARTERS:
            raise _Unsupported("not_a_fiscal_quarter")
        if f.unit != "USD":
            raise _Unsupported("unsupported_denomination")
        # Accept only the parser's canonical US-GAAP concepts or their bare aliases.
        concept = f.concept.removeprefix("us-gaap:")
        role = _CONCEPTS.get(concept)
        if role is None or role not in expected:
            raise _Unsupported("unexpected_concept")
        if (concept == TRADE_NOTE_CONCEPT) != cell.verified_trade_note_scope:
            raise _Unsupported("unverified_trade_receivables_scope")
        if role in chosen:
            raise _Unsupported("ambiguous_input")
        chosen[role] = cell
    if len(chosen) != len(expected):
        raise _Unsupported("missing_input")
    selected = [chosen[role] for role in expected]
    first = selected[0]
    facts = [entry.fact for entry in selected]
    base = first.fact
    if len({fact.fact_id for fact in facts}) != len(facts):
        raise _Unsupported("duplicate_source_id")
    contexts = {
        (
            entry.issuer_id,
            f.ticker,
            f.accession_number,
            f.raw_content_hash,
            f.form,
            f.period_start,
            f.period_end,
            f.fiscal_year,
            f.fiscal_period,
            entry.fiscal_year_start,
        )
        for entry, f in zip(selected, facts, strict=True)
    }
    if len(contexts) != 1:
        raise _Unsupported("inconsistent_input_context")
    if metric == "gross_margin_pct":
        if base.fiscal_period == "FY":
            if base.period_start != first.fiscal_year_start:
                raise _Unsupported("not_the_full_fiscal_year")
        elif (
            base.period_start is None
            or not 84 <= (base.period_end - base.period_start).days + 1 <= 98
        ):
            raise _Unsupported("not_a_standalone_quarter")
        if facts[1].value <= 0:
            raise _Unsupported("nonpositive_sales")
        with localcontext(Context(prec=34, rounding=ROUND_HALF_EVEN)):
            value = facts[0].value * 100 / facts[1].value
        unit = "percent"
    else:
        if base.period_start is not None:
            raise _Unsupported("balance_requires_instant")
        value = base.value
        unit = base.unit
    return Observation(
        first.issuer_id,
        base.fiscal_year,
        base.fiscal_period,
        base.period_start,
        base.period_end,
        value,
        unit,
        base.unit,
        tuple(f.fact_id for f in facts),
    )


def compare_filing_metric(
    metric: Metric,
    previous: Sequence[ContextFact],
    current: Sequence[ContextFact],
    *,
    as_of: datetime,
) -> MetricChange:
    """Compare eligible fiscal years or same-quarter periods year over year."""
    if metric not in _INPUTS:
        raise ValueError("unknown metric")
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    with localcontext(Context(prec=34, rounding=ROUND_HALF_EVEN)):
        try:
            old = _observation(metric, previous, as_of)
            new = _observation(metric, current, as_of)
            if old.issuer_id != new.issuer_id:
                raise _Unsupported("issuer_mismatch")
            if (
                metric == "net_trade_receivables"
                and previous[0].verified_trade_note_scope != current[0].verified_trade_note_scope
            ):
                raise _Unsupported("incomparable_trade_receivables_scope")
            if (old.fiscal_quarter == "FY") != (new.fiscal_quarter == "FY"):
                raise _Unsupported("mixed_fiscal_period_basis")
            if old.fiscal_quarter == "FY":
                if new.fiscal_year != old.fiscal_year + 1:
                    raise _Unsupported("not_consecutive_fiscal_years")
                new_start = current[0].fiscal_year_start
                if new_start is None or (new_start - old.end).days != 1:
                    raise _Unsupported("incomparable_fiscal_year_windows")
            else:
                if (
                    old.fiscal_quarter != new.fiscal_quarter
                    or new.fiscal_year != old.fiscal_year + 1
                ):
                    raise _Unsupported("not_same_quarter_year_over_year")
                if not 350 <= (new.end - old.end).days <= 380:
                    raise _Unsupported("incomparable_calendar")
                if old.start is not None and new.start is not None:
                    duration_change = (new.end - new.start) - (old.end - old.start)
                    if abs(duration_change.days) > 3:
                        raise _Unsupported("incomparable_quarter_length")
            if set(old.source_ids).intersection(new.source_ids):
                raise _Unsupported("duplicate_source_id")
        except _Unsupported as exc:
            return MetricChange(metric, as_of, "abstained", reason=str(exc))
        unit = "percentage_points" if metric == "gross_margin_pct" else new.denomination
        return MetricChange(
            metric,
            as_of,
            "compared",
            previous=old,
            current=new,
            delta=new.value - old.value,
            delta_unit=unit,
        )
