from datetime import UTC, date, datetime
from decimal import Decimal

from aegis.harness.research_writer import explain_filing_comparison
from aegis.pit_data.filing_change import MetricChange, Observation
from aegis.pit_data.filing_review import FilingComparison, FilingMetricObservation, FilingSourceCell

AS_OF = datetime(2025, 5, 8, tzinfo=UTC)
PREVIOUS_ACCESSION = "0000111111-24-000001"
CURRENT_ACCESSION = "0000111111-25-000001"
PREVIOUS = Observation(
    issuer_id="cik:0000111111",
    fiscal_year=2024,
    fiscal_quarter="Q1",
    start=date(2024, 1, 1),
    end=date(2024, 3, 31),
    value=Decimal("32"),
    value_unit="percent",
    denomination="USD",
    source_ids=("old-gross-profit", "old-net-sales"),
)
CURRENT = Observation(
    issuer_id="cik:0000111111",
    fiscal_year=2025,
    fiscal_quarter="Q1",
    start=date(2025, 1, 1),
    end=date(2025, 3, 31),
    value=Decimal("29"),
    value_unit="percent",
    denomination="USD",
    source_ids=("new-gross-profit", "new-net-sales"),
)


def _cells(observation: Observation, accession: str) -> tuple[FilingSourceCell, ...]:
    return tuple(
        FilingSourceCell(
            fact_id=fact_id,
            artifact_id=f"sec:0000111111:{accession}",
            accession=accession,
            concept=concept,
            label=concept,
            value=value,
            unit="USD",
            period_start=observation.start,
            period_end=observation.end,
            raw_content_hash="a" * 64,
            source_coordinate=f"#{fact_id}",
            source_url=f"https://www.sec.gov/filing#{fact_id}",
        )
        for fact_id, concept, value in zip(
            observation.source_ids,
            ("GrossProfit", "RevenueFromContractWithCustomerExcludingAssessedTax"),
            (observation.value, Decimal("100")),
            strict=True,
        )
    )


def _comparison() -> FilingComparison:
    return FilingComparison(
        as_of=AS_OF,
        previous_accession=PREVIOUS_ACCESSION,
        current_accession=CURRENT_ACCESSION,
        changes=(
            MetricChange(
                metric="gross_margin_pct",
                as_of=AS_OF,
                status="compared",
                previous=PREVIOUS,
                current=CURRENT,
                delta=Decimal("-3.0"),
                delta_unit="percentage_points",
            ),
        ),
        source_cells=(
            *_cells(PREVIOUS, PREVIOUS_ACCESSION),
            *_cells(CURRENT, CURRENT_ACCESSION),
        ),
    )


def test_template_explains_verified_change_with_all_operand_ids() -> None:
    draft = explain_filing_comparison(_comparison())

    assert draft.status == "supported"
    assert draft.comparison_coverage == 1.0
    assert draft.withheld == ()
    assert draft.presentation is None
    (claim,) = draft.claims
    assert claim.evidence_ids == (*PREVIOUS.source_ids, *CURRENT.source_ids)
    assert claim.text == (
        "Gross margin was 32% at 2024-03-31 and 29% at 2025-03-31, "
        "a change of -3 percentage points."
    )


def test_template_withholds_claim_if_operand_is_missing_but_preserves_other_side() -> None:
    source = _comparison()
    incomplete = source.model_copy(update={"source_cells": source.source_cells[:-1]})
    draft = explain_filing_comparison(incomplete)

    assert draft.status == "partial"
    assert draft.comparison_coverage == 0.0
    assert [entry.reason for entry in draft.withheld] == ["verified_source_missing"]
    (claim,) = draft.claims
    assert claim.kind == "observation"
    assert claim.evidence_ids == PREVIOUS.source_ids
    assert claim.text == "Gross margin was 32% at 2024-03-31."


def test_template_keeps_independent_observation_after_calculator_abstains() -> None:
    source = FilingComparison(
        as_of=AS_OF,
        previous_accession=PREVIOUS_ACCESSION,
        current_accession=CURRENT_ACCESSION,
        changes=(MetricChange("gross_margin_pct", AS_OF, "abstained", reason="missing_input"),),
        observations=(
            FilingMetricObservation(
                metric="gross_margin_pct", side="previous", observation=PREVIOUS
            ),
        ),
        source_cells=_cells(PREVIOUS, PREVIOUS_ACCESSION),
    )
    draft = explain_filing_comparison(source)
    assert draft.status == "partial"
    assert draft.withheld[0].reason == "missing_input"
    assert draft.claims[0].evidence_ids == PREVIOUS.source_ids
