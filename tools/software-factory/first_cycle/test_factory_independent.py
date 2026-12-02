"""Independent acceptance examples for the public quarterly comparison contract."""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256

import pytest

from aegis.contracts import FilingFact
from aegis.fundamentals.filing_change import ContextFact, compare_filing_metric


def reported(
    year: int,
    concept: str,
    amount: str,
    *,
    ticker: str = "ACME",
    issuer: str = "issuer-17",
    fact_id: str | None = None,
    published: datetime | None = None,
    accession: str | None = None,
    fiscal_year: int | None = None,
    revision: int = 0,
    dimensions: tuple[tuple[str, str], ...] | None = (),
) -> ContextFact:
    at = published or datetime(year, 5, 1, 20, tzinfo=UTC)
    document = accession or f"{issuer}-Q1-{year}"
    raw = FilingFact(
        fact_id=fact_id or f"{document}:{concept}:{year}",
        ticker=ticker,
        concept="us-gaap:" + concept,
        value=Decimal(amount),
        unit="USD",
        period_start=None if concept == "InventoryNet" else date(year, 1, 1),
        period_end=date(year, 3, 31),
        fiscal_period="Q1",
        fiscal_year=fiscal_year if fiscal_year is not None else year,
        form="10-Q/A" if revision else "10-Q",
        accepted_at=at,
        filed_at=at,
        available_at=at,
        accession_number=document,
        source_coordinate=f"balance-sheet/{concept}/{year}/column",
        raw_content_hash=sha256(document.encode()).hexdigest(),
        revision=revision,
        supersedes_fact_id="old-row" if revision else None,
    )
    return ContextFact(fact=raw, issuer_id=issuer, dimensions=dimensions)


def test_issuer_rebrand_is_comparable_and_ticker_reassignment_is_not() -> None:
    old = reported(2024, "InventoryNet", "120.12", ticker="OLD")
    current = reported(2025, "InventoryNet", "100.10", ticker="NEW")
    reused = reported(2025, "InventoryNet", "100.10", ticker="OLD", issuer="different-issuer")
    as_of = current.fact.available_at
    renamed = compare_filing_metric("inventory_balance", [old], [current], as_of=as_of)
    assert renamed.status == "compared" and renamed.delta == Decimal("-20.02")
    unrelated = compare_filing_metric("inventory_balance", [old], [reused], as_of=as_of)
    assert unrelated.status == "abstained" and unrelated.delta is None


def test_comparative_columns_in_one_public_filing_keep_separate_evidence() -> None:
    published = datetime(2025, 5, 1, 20, tzinfo=UTC)
    old = reported(2024, "InventoryNet", "41", published=published, accession="single-accession")
    new = reported(2025, "InventoryNet", "34", published=published, accession="single-accession")
    out = compare_filing_metric("inventory_balance", [old], [new], as_of=published)
    assert out.status == "compared" and out.delta == -7
    assert out.previous and out.previous.source_ids == (old.fact.fact_id,)
    assert out.current and out.current.source_ids == (new.fact.fact_id,)
    duplicate = reported(2025, "InventoryNet", "34", fact_id=old.fact.fact_id)
    invalid = compare_filing_metric("inventory_balance", [old], [duplicate], as_of=published)
    assert invalid.status == "abstained" and invalid.delta is None


def test_late_prior_period_amendment_uses_the_precise_visibility_instant() -> None:
    eastern_offset = timezone(timedelta(hours=-4))
    amended_at = datetime(2025, 5, 3, 17, 10, tzinfo=eastern_offset)
    old = reported(2024, "InventoryNet", "48", published=amended_at, revision=1)
    current = reported(2025, "InventoryNet", "50")
    utc_cutoff = amended_at.astimezone(UTC)
    before = compare_filing_metric(
        "inventory_balance", [old], [current], as_of=utc_cutoff - timedelta(microseconds=1)
    )
    at_publication = compare_filing_metric("inventory_balance", [old], [current], as_of=utc_cutoff)
    assert before.status == "abstained" and before.delta is None
    assert at_publication.status == "compared" and at_publication.delta == Decimal("2")


def test_quarter_labels_cannot_hide_a_two_year_calendar_gap() -> None:
    old = reported(2023, "InventoryNet", "37", fiscal_year=2024)
    new = reported(2025, "InventoryNet", "40")
    result = compare_filing_metric("inventory_balance", [old], [new], as_of=new.fact.available_at)
    assert result.status == "abstained" and result.delta is None


@pytest.mark.parametrize("bad_dimension", [None, (("RegionAxis", "DomesticMember"),)])
def test_negative_gross_margin_is_valid_but_a_segment_denominator_is_not(
    bad_dimension: tuple[tuple[str, str], ...] | None,
) -> None:
    old = [reported(2024, "GrossProfit", "-6"), reported(2024, "SalesRevenueNet", "40")]
    new = [reported(2025, "GrossProfit", "6"), reported(2025, "Revenues", "50")]
    as_of = new[1].fact.available_at
    signed = compare_filing_metric("gross_margin_pct", old, new, as_of=as_of)
    assert signed.status == "compared" and signed.delta == Decimal("27")
    assert signed.delta_unit == "percentage_points"

    bad_sales = reported(2025, "Revenues", "50", dimensions=bad_dimension)
    mixed = compare_filing_metric("gross_margin_pct", old, [new[0], bad_sales], as_of=as_of)
    assert mixed.status == "abstained" and mixed.delta is None
