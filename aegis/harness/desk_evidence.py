"""Build an investment-desk evidence packet from a verified SEC filing comparison."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal

from aegis.harness.desk_contracts import DeskEvidence, DeskPacket
from aegis.harness.research_writer import CitedDraftClaim, explain_filing_comparison
from aegis.pit_data.archive import PITArchiveError, read_artifact_ledger
from aegis.pit_data.filing_change import TRADE_NOTE_CONCEPT, TRADE_NOTE_LABEL
from aegis.pit_data.filing_review import FilingSourceCell, compare_archived_filings

_CELL_LABELS = {
    "us-gaap:GrossProfit": "gross profit",
    "us-gaap:Revenues": "net sales",
    "us-gaap:SalesRevenueNet": "net sales",
    "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax": "net sales",
    "us-gaap:InventoryNet": "net inventory",
    "us-gaap:AccountsReceivableNetCurrent": "net trade receivables",
    f"us-gaap:{TRADE_NOTE_CONCEPT}": TRADE_NOTE_LABEL.lower(),
}


def _cell_excerpt(cell: FilingSourceCell) -> str:
    period = (
        f"at {cell.period_end.isoformat()}"
        if cell.period_start is None
        else f"from {cell.period_start.isoformat()} through {cell.period_end.isoformat()}"
    )
    label = _CELL_LABELS.get(cell.concept, cell.concept)
    return (
        f"Consolidated {label} was {cell.value:f} {cell.unit} {period}. "
        f"XBRL concept {cell.concept}. Filing accession {cell.accession}. "
        f"Raw filing SHA-256 {cell.raw_content_hash}."
    )


def _comparison_evidence(
    claims: tuple[CitedDraftClaim, ...], source_cells: dict[str, DeskEvidence]
) -> tuple[DeskEvidence, ...]:
    calculated: list[DeskEvidence] = []
    for claim in claims:
        if claim.kind != "comparison" or not set(claim.evidence_ids).issubset(source_cells):
            continue
        source_ids = ", ".join(claim.evidence_ids)
        excerpt = f"{claim.text} Calculated from verified filing cells {source_ids}."
        digest = sha256(excerpt.encode("utf-8")).hexdigest()
        calculated.append(
            DeskEvidence(
                source_id=f"filing-comparison:{digest}",
                available_at=max(source_cells[item].available_at for item in claim.evidence_ids),
                text=excerpt,
                content_hash=digest,
            )
        )
    return tuple(calculated)


def filing_desk_packet(
    root: str | Path,
    previous: str,
    current: str,
    *,
    as_of: datetime,
    question: str,
    dataset_kind: Literal["synthetic", "archived"],
    annual_comparisons: bool = True,
    trade_note_receivables: bool = True,
) -> DeskPacket:
    """Use point-in-time source cells and their verified filing comparisons.

    The archive operator declares the dataset kind. The hash check binds cells
    to their stored filing bytes and retrieval receipt for either kind.
    """
    if dataset_kind not in {"synthetic", "archived"}:
        raise ValueError("filing desk dataset kind must identify an archive or synthetic fixture")

    comparison = compare_archived_filings(
        root,
        previous,
        current,
        as_of=as_of,
        annual_comparisons=annual_comparisons,
        trade_note_receivables=trade_note_receivables,
    )
    baseline = explain_filing_comparison(comparison)
    cited = dict.fromkeys(
        source_id for claim in baseline.claims for source_id in claim.evidence_ids
    )
    source_cells: dict[str, DeskEvidence] = {}
    if cited:
        cells = {cell.fact_id: cell for cell in comparison.source_cells}
        ledger = Path(root).resolve() / "normalized" / "artifact_ledger.jsonl"
        captures = {row.artifact_id: row for row in read_artifact_ledger(ledger)}
        for source_id in cited:
            cell = cells.get(source_id)
            if cell is None:
                continue
            capture = captures.get(cell.artifact_id)
            if (
                capture is None
                or capture.available_at > as_of
                or capture.accepted_at is None
                or capture.accepted_at > as_of
                or capture.accession != cell.accession
                or capture.sha256 != cell.raw_content_hash
            ):
                raise PITArchiveError("filing source does not match the eligible archive capture")
            excerpt = _cell_excerpt(cell)
            source_cells[source_id] = DeskEvidence(
                source_id=source_id,
                available_at=capture.available_at,
                text=excerpt,
                content_hash=sha256(excerpt.encode("utf-8")).hexdigest(),
                source_url=cell.source_url if dataset_kind == "archived" else None,
            )
    return DeskPacket(
        question=question,
        as_of=comparison.as_of,
        dataset_kind=dataset_kind,
        evidence=(*source_cells.values(), *_comparison_evidence(baseline.claims, source_cells)),
    )
