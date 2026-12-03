"""Cited research-draft baseline for archived filing comparisons."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from aegis.harness.writer_model import WriterModelDecision, WriterModelRouter
from aegis.pit_data.filing_change import TRADE_NOTE_CONCEPT, TRADE_NOTE_LABEL, Metric, Observation
from aegis.pit_data.filing_review import FilingComparison, FilingSourceCell

_LABELS: dict[Metric, str] = {
    "gross_margin_pct": "Gross margin",
    "inventory_balance": "Inventory",
    "net_trade_receivables": "Net trade receivables",
}


class CitedDraftClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    metric: Metric
    kind: Literal["comparison", "observation"]
    text: str
    evidence_ids: tuple[str, ...] = Field(min_length=1)


class WithheldMetric(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    metric: Metric
    reason: str


class DraftExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    version: str = "cited-filing-template-v1"
    as_of: AwareDatetime
    previous_accession: str
    current_accession: str
    status: Literal["supported", "partial", "abstained"]
    comparison_coverage: float = Field(ge=0, le=1)
    claims: tuple[CitedDraftClaim, ...]
    withheld: tuple[WithheldMetric, ...]
    presentation: WriterModelDecision | None = None


def _format_value(value: Decimal, unit: str, *, signed: bool = False) -> str:
    number = format(value, "+f" if signed else "f")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    if unit == "percent":
        return f"{number}%"
    return f"{number} {unit.replace('_', ' ')}"


def _validated_observation(
    metric: Metric,
    value: Observation | None,
    accession: str,
    cells: dict[str, FilingSourceCell],
) -> Observation | None:
    expected_inputs = 2 if metric == "gross_margin_pct" else 1
    if value is None or len(value.source_ids) != expected_inputs or not value.value.is_finite():
        return None
    if len(set(value.source_ids)) != len(value.source_ids):
        return None
    for source_id in value.source_ids:
        source = cells.get(source_id)
        if (
            source is None
            or source.accession != accession
            or source.period_start != value.start
            or source.period_end != value.end
            or source.unit != value.denomination
        ):
            return None
    return value


def _claim_label(
    metric: Metric, source_ids: tuple[str, ...], cells: dict[str, FilingSourceCell]
) -> str:
    if metric == "net_trade_receivables" and all(
        cells[source_id].concept == f"us-gaap:{TRADE_NOTE_CONCEPT}" for source_id in source_ids
    ):
        return TRADE_NOTE_LABEL
    return _LABELS[metric]


def explain_filing_comparison(
    comparison: FilingComparison,
    *,
    presentation_router: WriterModelRouter | None = None,
    mode: Literal["historical", "replay", "live_research"] = "historical",
) -> DraftExplanation:
    """Render only the trusted calculator's values with all their input citations."""
    cells = {cell.fact_id: cell for cell in comparison.source_cells}
    if len(cells) != len(comparison.source_cells):
        raise ValueError("duplicate filing source identifiers")
    metrics = tuple(change.metric for change in comparison.changes)
    if len(set(metrics)) != len(metrics):
        raise ValueError("duplicate filing metrics")
    individual = {(item.metric, item.side): item.observation for item in comparison.observations}
    if len(individual) != len(comparison.observations):
        raise ValueError("duplicate filing observations")

    claims: dict[str, CitedDraftClaim] = {}
    observations: list[CitedDraftClaim] = []
    withheld: list[WithheldMetric] = []
    for change in comparison.changes:
        if change.as_of != comparison.as_of:
            raise ValueError("filing metric cutoff differs from comparison cutoff")
        metric = change.metric
        old = _validated_observation(metric, change.previous, comparison.previous_accession, cells)
        new = _validated_observation(metric, change.current, comparison.current_accession, cells)
        if (
            change.status == "compared"
            and old is not None
            and new is not None
            and change.delta is not None
            and change.delta.is_finite()
            and change.delta_unit is not None
        ):
            old_amount = _format_value(old.value, old.value_unit)
            new_amount = _format_value(new.value, new.value_unit)
            delta = _format_value(change.delta, change.delta_unit, signed=True)
            source_ids = (*old.source_ids, *new.source_ids)
            name = _claim_label(metric, source_ids, cells)
            claims[metric] = CitedDraftClaim(
                metric=metric,
                kind="comparison",
                text=(
                    f"{name} was {old_amount} at {old.end} and {new_amount} "
                    f"at {new.end}, a change of {delta}."
                ),
                evidence_ids=source_ids,
            )
            continue
        withheld.append(
            WithheldMetric(metric=metric, reason=change.reason or "verified_source_missing")
        )
        old = old or _validated_observation(
            metric, individual.get((metric, "previous")), comparison.previous_accession, cells
        )
        new = new or _validated_observation(
            metric, individual.get((metric, "current")), comparison.current_accession, cells
        )
        for observation in (old, new):
            if observation is None:
                continue
            amount = _format_value(observation.value, observation.value_unit)
            name = _claim_label(metric, observation.source_ids, cells)
            observations.append(
                CitedDraftClaim(
                    metric=metric,
                    kind="observation",
                    text=f"{name} was {amount} at {observation.end}.",
                    evidence_ids=observation.source_ids,
                )
            )

    presentation = None
    order = tuple(claims)
    if presentation_router is not None and len(order) > 1:
        request = json.dumps(
            {
                "task": "Order every supported metric by review relevance. Return metric_order.",
                "as_of": comparison.as_of.isoformat(),
                "previous_accession": comparison.previous_accession,
                "current_accession": comparison.current_accession,
                "claims": [claim.model_dump(mode="json") for claim in claims.values()],
            },
            sort_keys=True,
        ).encode()
        presentation = presentation_router.order_metrics(order, request, mode=mode)
        order = presentation.metric_order
    output = (*(claims[metric] for metric in order), *observations)
    status: Literal["supported", "partial", "abstained"] = "abstained"
    if output:
        status = "partial" if withheld else "supported"
    return DraftExplanation(
        as_of=comparison.as_of,
        previous_accession=comparison.previous_accession,
        current_accession=comparison.current_accession,
        status=status,
        comparison_coverage=len(claims) / len(metrics) if metrics else 0.0,
        claims=output,
        withheld=tuple(withheld),
        presentation=presentation,
    )
