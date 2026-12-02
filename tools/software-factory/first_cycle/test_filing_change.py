from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from typing import Any

import pytest

from aegis.contracts import FilingFact
from aegis.fundamentals.filing_change import ContextFact, Metric, compare_filing_metric

T = datetime(2025, 8, 15, 14, tzinfo=UTC)


def cell(year: int, name: str, value: str) -> ContextFact:
    published = T.replace(year=year)
    flow = name in {"GrossProfit", "Revenues"}
    f = FilingFact(
        fact_id=f"{year}-{name}",
        ticker="TEST",
        concept="us-gaap:" + name,
        value=Decimal(value),
        unit="USD",
        period_start=date(year, 4, 1) if flow else None,
        period_end=date(year, 6, 30),
        fiscal_year=year,
        fiscal_period="Q2",
        form="10-Q",
        accession_number=f"example-accession-{year}",
        filed_at=published,
        accepted_at=published,
        available_at=published,
        source_coordinate=f"statement/table[0]/{name}",
        raw_content_hash="a" * 64,
        revision=0,
    )
    return ContextFact(fact=f, issuer_id="0000000001", dimensions=())


def amended_input(input_cell: ContextFact, **changes: Any) -> ContextFact:
    fields = input_cell.fact.model_dump() | changes
    return replace(input_cell, fact=FilingFact.model_validate(fields))


def margin(year: int, gross: str) -> list[ContextFact]:
    return [cell(year, "GrossProfit", gross), cell(year, "Revenues", "100")]


def test_margin_scale_lineage_and_permutation_stability() -> None:
    old, new = margin(2024, "32"), margin(2025, "29")
    out = compare_filing_metric("gross_margin_pct", old, new, as_of=T)
    assert out.status == "compared"
    assert out.previous is not None and out.current is not None
    assert out.previous.value == 32 and out.current.value == 29
    assert out.delta == Decimal("-3")
    assert out.delta_unit == "percentage_points"
    assert out.current.source_ids == ("2025-GrossProfit", "2025-Revenues")
    assert out == compare_filing_metric("gross_margin_pct", old[::-1], new[::-1], as_of=T)


def test_arithmetic_is_independent_of_callers_decimal_precision() -> None:
    old = [cell(2024, "GrossProfit", "1"), cell(2024, "Revenues", "3")]
    new = [cell(2025, "GrossProfit", "2"), cell(2025, "Revenues", "3")]
    expected = compare_filing_metric("gross_margin_pct", old, new, as_of=T)
    with localcontext() as ctx:
        ctx.prec = 2
        assert compare_filing_metric("gross_margin_pct", old, new, as_of=T) == expected


@pytest.mark.parametrize(
    ("metric", "concept"),
    [
        ("inventory_balance", "InventoryNet"),
        ("net_trade_receivables", "AccountsReceivableNetCurrent"),
    ],
)
def test_balances_are_monetary_instants(metric: Metric, concept: str) -> None:
    old = [cell(2024, concept, "102.03")]
    new = [cell(2025, concept, "104.77")]
    out = compare_filing_metric(metric, old, new, as_of=T)
    assert (out.delta, out.delta_unit) == (Decimal("2.74"), "USD")
    assert (
        out.current is not None
        and out.current.start is None
        and out.current.end == date(2025, 6, 30)
    )


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("available_at", T + timedelta(seconds=1), "input_after_cutoff"),
        ("unit", "EUR", "unsupported_denomination"),
        ("form", "8-K", "unsupported_form"),
        ("fiscal_period", "Q1", "not_same_quarter_year_over_year"),
        ("period_start", date(2025, 1, 1), "balance_requires_instant"),
        ("concept", "issuer:InventoryNet", "unexpected_concept"),
        ("is_one_time", True, "unsupported_accounting_scope"),
    ],
)
def test_ineligible_balances_abstain(field: str, value: object, reason: str) -> None:
    old, new = cell(2024, "InventoryNet", "100"), cell(2025, "InventoryNet", "200")
    out = compare_filing_metric(
        "inventory_balance", [old], [amended_input(new, **{field: value})], as_of=T
    )
    assert out.status == "abstained" and out.reason == reason
    assert out.current is None and out.previous is None and out.delta is None


def test_future_amendment_cannot_replace_old_receipt() -> None:
    old, original = cell(2024, "InventoryNet", "100"), cell(2025, "InventoryNet", "125")
    cutoff = T + timedelta(days=4)
    amend = amended_input(
        original,
        revision=1,
        supersedes_fact_id=original.fact.fact_id,
        fact_id="amend-fact",
        accession_number="amend-accession",
        form="10-Q/A",
        value=Decimal("122"),
        filed_at=cutoff,
        accepted_at=cutoff,
        available_at=cutoff,
    )
    before = compare_filing_metric("inventory_balance", [old], [original], as_of=T)
    assert before.delta == 25
    assert (
        compare_filing_metric("inventory_balance", [old], [amend], as_of=T).reason
        == "input_after_cutoff"
    )
    assert compare_filing_metric("inventory_balance", [old], [amend], as_of=cutoff).delta == 22
    assert before.current is not None and before.current.source_ids == ("2025-InventoryNet",)


def test_ytd_and_14_week_flows_do_not_create_quarterly_growth() -> None:
    old, new = margin(2024, "30"), margin(2025, "33")
    for start, reason in [
        (date(2025, 1, 1), "not_a_standalone_quarter"),
        (date(2025, 3, 25), "incomparable_quarter_length"),
    ]:
        packet = [amended_input(c, period_start=start) for c in new]
        assert compare_filing_metric("gross_margin_pct", old, packet, as_of=T).reason == reason


def test_incomplete_ambiguous_mixed_and_zero_revenue_abstain() -> None:
    old, new = margin(2024, "30"), margin(2025, "33")
    for packet, reason in [
        (new[:1], "missing_input"),
        (new + new[:1], "ambiguous_input"),
        (
            [new[0], amended_input(new[1], accession_number="different")],
            "inconsistent_input_context",
        ),
        ([new[0], amended_input(new[1], value=Decimal("0"))], "nonpositive_sales"),
    ]:
        assert compare_filing_metric("gross_margin_pct", old, packet, as_of=T).reason == reason


def test_consolidated_context_and_stable_issuer_are_required() -> None:
    old, new = cell(2024, "InventoryNet", "100"), cell(2025, "InventoryNet", "125")
    for item, reason in [
        (replace(new, issuer_id="0000000002"), "issuer_mismatch"),
        (replace(new, dimensions=None), "unverified_consolidated_context"),
        (replace(new, dimensions=(("Segment", "EMEA"),)), "unverified_consolidated_context"),
    ]:
        assert compare_filing_metric("inventory_balance", [old], [item], as_of=T).reason == reason


def test_naive_cutoff_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        compare_filing_metric("inventory_balance", [], [], as_of=datetime(2025, 8, 15))
