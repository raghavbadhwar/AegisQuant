"""Same-period SEC corrections with separately verified filing and note cells."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Context, Decimal, localcontext
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

from pydantic import AwareDatetime, BaseModel, ConfigDict

from aegis.contracts import canonical_sha256

from .archive import PITArchiveError, read_artifact_ledger
from .filing_change import _CONCEPTS, ContextFact
from .filing_review import (
    _ACCESSION,
    _ANCHOR,
    _GAAP,
    _HTML,
    _INLINE,
    _MONTH_NAMES,
    _XBRLI,
    FilingSourceCell,
    _context,
    _filing_cells,
    _hidden,
    _is_error_correction_note,
    _qname,
    _source,
    _table_label,
    _tree,
    _UnsupportedFiling,
    _value,
)
from .models import PITArtifact

RestatementMetric = Literal["inventory_balance", "gross_profit", "net_sales"]
_METRICS: tuple[RestatementMetric, ...] = ("inventory_balance", "gross_profit", "net_sales")
_ROLE = dict(zip(_METRICS, ("inventory", "gross_profit", "net_sales"), strict=True))
_CAPTIONS = {
    "inventory_balance": re.compile(r"(?:net )?inventor(?:y|ies)(?:, net)?", re.I),
    "gross_profit": re.compile(r"gross profit", re.I),
    "net_sales": re.compile(r"(?:(?:total|net) )?(?:net )?(?:sales|revenues?)", re.I),
}
_DATE = r"[A-Za-z]+ [0-9]{1,2}, [0-9]{4}"
_LINK = re.compile(
    rf"This Amendment No\. [1-9][0-9]* on Form 10-Q/A"
    rf"(?: \(this [\u201c\u201d\"]Amendment[\u201c\u201d\"]\))?"
    rf" amends our Quarterly Report on Form 10-Q for the period ended (?P<period>{_DATE}),"
    rf" which was originally filed(?: with the Securities and Exchange Commission"
    rf"(?: \(the [\u201c\u201d\"]SEC[\u201c\u201d\"]\))?)? on (?P<filed>{_DATE})"
    rf"(?: \(the [\u201c\u201d\"]Original Filing[\u201c\u201d\"]\))?\.",
    re.I,
)
_XBRLDI = "{http://xbrl.org/2006/xbrldi}"
_SRT = re.compile(r"https?://fasb\.org/srt/[0-9]{4}(?:-[0-9]{2}-[0-9]{2})?")
_MEMBERS = (
    "ScenarioPreviouslyReportedMember",
    "RevisionOfPriorPeriodErrorCorrectionAdjustmentMember",
    "",
)
_NOTE_HEADERS = ("as previously reported", "restatement adjustment", "as restated")
_CELL_TAGS = {f"{_HTML}td", f"{_HTML}th"}
_ROW_GROUP_TAGS = {f"{_HTML}thead", f"{_HTML}tbody", f"{_HTML}tfoot"}
_INLINE_NUMERIC = {f"{prefix}nonFraction" for prefix in _INLINE}


class _RestatementContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FilingVintage(_RestatementContract):
    accession: str
    form: str
    filed_at: AwareDatetime
    accepted_at: AwareDatetime
    available_at: AwareDatetime
    raw_content_hash: str
    source_url: str


class FilingAmendmentLink(_RestatementContract):
    original_filing_date: date
    period_end: date
    note_text: str
    source_url: str


class RestatementReconciliation(_RestatementContract):
    previous: FilingSourceCell
    adjustment: FilingSourceCell
    current: FilingSourceCell


class RestatementChange(_RestatementContract):
    metric: RestatementMetric
    status: Literal["compared", "abstained"]
    reason: str | None = None
    previous: FilingSourceCell | None = None
    current: FilingSourceCell | None = None
    delta: Decimal | None = None
    delta_unit: Literal["USD"] | None = None
    reconciliation: RestatementReconciliation | None = None


class FilingRestatement(_RestatementContract):
    as_of: AwareDatetime
    previous_accession: str
    current_accession: str
    status: Literal["compared", "partial", "abstained"]
    reason: str | None = None
    previous_vintage: FilingVintage | None = None
    current_vintage: FilingVintage | None = None
    linkage: FilingAmendmentLink | None = None
    changes: tuple[RestatementChange, ...]
    source_cells: tuple[FilingSourceCell, ...] = ()


@dataclass(frozen=True)
class _Document:
    artifact: PITArtifact
    root: ET.Element
    namespaces: dict[str, str]
    parents: dict[ET.Element, ET.Element]
    ids: Counter[str | None]
    contexts: dict[str, ET.Element]
    usd_units: set[str]
    url: str
    cik: str
    report_end: date


def _document(lake: Path, artifact: PITArtifact, report_end: date) -> _Document:
    body, url, cik = _source(lake, artifact)
    root, namespaces = _tree(body)
    ids = Counter(node.get("id") for node in root.iter())
    contexts: dict[str, ET.Element] = {}
    units: set[str] = set()
    for node in root.iter():
        key = node.get("id", "")
        if not key or ids[key] != 1:
            continue
        if node.tag == f"{_XBRLI}context":
            contexts[key] = node
        if node.tag == f"{_XBRLI}unit" and len(node) == 1:
            currency = node.findtext(f"{_XBRLI}measure", "")
            if _qname(currency, namespaces) == ("http://www.xbrl.org/2003/iso4217", "USD"):
                units.add(key)
    return _Document(
        artifact,
        root,
        namespaces,
        {child: node for node in root.iter() for child in node},
        ids,
        contexts,
        units,
        url,
        cik,
        report_end,
    )


def _text(node: ET.Element) -> str:
    return " ".join("".join(node.itertext()).split())


def _visible(node: ET.Element, document: _Document) -> bool:
    ancestor: ET.Element | None = node
    while ancestor is not None:
        if _hidden(ancestor):
            return False
        ancestor = document.parents.get(ancestor)
    return True


def _date(text: str) -> date:
    month, day, year = text.replace(",", "").split()
    return date(int(year), _MONTH_NAMES.index(month.title()) + 1, int(day))


def _note_link(document: _Document) -> FilingAmendmentLink:
    found = []
    for heading in document.root.iter():
        if heading.tag not in {f"{_HTML}p", f"{_HTML}div", f"{_HTML}h2", f"{_HTML}h3"}:
            continue
        if _text(heading).casefold() != "explanatory note" or not _visible(heading, document):
            continue
        parent = document.parents.get(heading)
        if parent is None or any(_hidden(child) for child in heading.iter()):
            continue
        siblings = list(parent)
        index = siblings.index(heading)
        paragraph = next((node for node in siblings[index + 1 : index + 5] if _text(node)), None)
        if paragraph is None or paragraph.tag not in {f"{_HTML}p", f"{_HTML}div"}:
            continue
        text = _text(paragraph)
        match = _LINK.fullmatch(text)
        if match is None or any(_hidden(child) for child in paragraph.iter()):
            continue
        try:
            period_end, original_date = _date(match["period"]), _date(match["filed"])
        except ValueError:
            continue
        anchor = paragraph.get("id") or heading.get("id") or ""
        url = document.url
        if _ANCHOR.fullmatch(anchor) and document.ids[anchor] == 1:
            url += "#" + anchor
        found.append(
            FilingAmendmentLink(
                original_filing_date=original_date,
                period_end=period_end,
                note_text=text,
                source_url=url,
            )
        )
    if len(found) != 1:
        raise _UnsupportedFiling("unverified_amendment_linkage")
    return found[0]


def _vintage(artifact: PITArtifact, url: str) -> FilingVintage:
    if artifact.filed_at is None or artifact.accepted_at is None:
        raise _UnsupportedFiling("verified_acceptance_time_unavailable")
    return FilingVintage(
        accession=artifact.source_record_id,
        form=artifact.form or "",
        filed_at=artifact.filed_at,
        accepted_at=artifact.accepted_at,
        available_at=artifact.available_at,
        raw_content_hash=artifact.sha256,
        source_url=url,
    )


def _operand(
    cells: tuple[tuple[ContextFact, FilingSourceCell], ...], metric: RestatementMetric
) -> tuple[ContextFact, FilingSourceCell]:
    eligible = []
    for context, source in cells:
        if _CONCEPTS[context.fact.concept.removeprefix("us-gaap:")] != _ROLE[metric]:
            continue
        if not _CAPTIONS[metric].fullmatch(source.label):
            continue
        start = source.period_start
        if metric == "inventory_balance":
            matches_period = start is None
        else:
            matches_period = start is not None and 84 <= (source.period_end - start).days + 1 <= 98
        if matches_period:
            eligible.append((context, source))
    if not eligible:
        raise _UnsupportedFiling("missing_input")
    if len({(source.period_start, source.period_end, source.value) for _, source in eligible}) != 1:
        raise _UnsupportedFiling("ambiguous_input")
    return eligible[0]


def _period_context(
    node: ET.Element, document: _Document
) -> tuple[tuple[date | None, date] | None, str | None]:
    entity = node.find(f"{_XBRLI}entity")
    period = node.find(f"{_XBRLI}period")
    if len(node) != 2 or entity is None or period is None:
        return None, None
    identifier = entity.find(f"{_XBRLI}identifier")
    if identifier is None:
        return None, None
    consolidated = ET.Element(f"{_XBRLI}context")
    ET.SubElement(consolidated, f"{_XBRLI}entity").append(identifier)
    consolidated.append(period)
    dates = _context(consolidated, document.cik, document.report_end)
    if len(entity) == 1:
        return dates, ""
    segment = entity.find(f"{_XBRLI}segment")
    if len(entity) != 2 or segment is None or len(segment) != 1:
        return dates, None
    member = segment[0]
    dimension_uri, axis = _qname(member.get("dimension", ""), document.namespaces)
    member_uri, role = _qname((member.text or "").strip(), document.namespaces)
    if (
        member.tag != f"{_XBRLDI}explicitMember"
        or len(member)
        or not _SRT.fullmatch(dimension_uri)
        or member_uri != dimension_uri
        or axis != "RestatementAxis"
        or role not in _MEMBERS[:2]
    ):
        return dates, None
    return dates, role


def _note_rows(document: _Document) -> list[ET.Element]:
    rows: list[ET.Element] = []
    for note in document.root.iter():
        if not _is_error_correction_note(note, document.namespaces) or not _visible(note, document):
            continue
        for table in note.iter(f"{_HTML}table"):
            if not _visible(table, document) or _inside_table(table, note, document):
                continue
            group = [
                row for row in table.iter(f"{_HTML}tr") if _direct_table_row(row, table, document)
            ]
            for index, row in enumerate(group):
                labels = tuple(
                    text.casefold()
                    for cell in row
                    if cell.tag in _CELL_TAGS and (text := _text(cell))
                )
                if labels == _NOTE_HEADERS and not any(_hidden(child) for child in row.iter()):
                    rows.extend(group[index + 1 :])
                    break
    return rows


def _inside_table(node: ET.Element, note: ET.Element, document: _Document) -> bool:
    parent = document.parents.get(node)
    while parent is not None and parent is not note:
        if parent.tag == f"{_HTML}table":
            return True
        parent = document.parents.get(parent)
    return False


def _direct_table_row(row: ET.Element, table: ET.Element, document: _Document) -> bool:
    parent = document.parents.get(row)
    return parent is table or (
        parent is not None
        and parent.tag in _ROW_GROUP_TAGS
        and document.parents.get(parent) is table
    )


def _row_value_cell(fact: ET.Element, row: ET.Element, document: _Document) -> ET.Element | None:
    candidate = document.parents.get(fact)
    while candidate is not None and candidate.tag not in {f"{_HTML}tr", f"{_HTML}table"}:
        parent = document.parents.get(candidate)
        if parent is row:
            return candidate if candidate.tag in _CELL_TAGS else None
        candidate = parent
    return None


def _note_row_scope(
    row: ET.Element, facts: tuple[ET.Element, ...], metric: RestatementMetric, document: _Document
) -> bool:
    visible_cells = [
        cell for cell in row if cell.tag in _CELL_TAGS and _visible(cell, document) and _text(cell)
    ]
    if not visible_cells:
        return False
    caption = visible_cells[0]
    if not _CAPTIONS[metric].fullmatch(_text(caption)) or any(
        _hidden(node) for node in caption.iter()
    ):
        return False
    value_cells = tuple(_row_value_cell(fact, row, document) for fact in facts)
    return all(cell in visible_cells[1:] for cell in value_cells) and len(set(value_cells)) == 3


def _note_cell(
    node: ET.Element, document: _Document, source: FilingSourceCell, concept: str
) -> FilingSourceCell:
    anchor = node.get("id", "")
    value = _value(node, document.namespaces, allow_2015_numdotdecimal=True)
    label = _table_label(node, document.parents, strict_caption=True)
    if (
        not _ANCHOR.fullmatch(anchor)
        or document.ids[anchor] != 1
        or node.get("unitRef", "") not in document.usd_units
        or value is None
        or label is None
        or any(_hidden(child) for child in node.iter())
    ):
        raise _UnsupportedFiling("unreconciled_adjustment")
    coordinate = "#" + anchor
    return FilingSourceCell(
        fact_id=canonical_sha256([source.artifact_id, source.raw_content_hash, coordinate]),
        artifact_id=source.artifact_id,
        accession=source.accession,
        concept=concept,
        label=label,
        value=value,
        unit="USD",
        period_start=source.period_start,
        period_end=source.period_end,
        raw_content_hash=source.raw_content_hash,
        source_coordinate=coordinate,
        source_url=document.url + coordinate,
    )


def _reconciliation(
    document: _Document,
    rows: list[ET.Element],
    metric: RestatementMetric,
    previous: FilingSourceCell,
    current: FilingSourceCell,
) -> RestatementReconciliation | None:
    expected = (current.period_start, current.period_end)
    matches = []
    for row in rows:
        cells = []
        for node in row.iter():
            if node.tag not in _INLINE_NUMERIC or not _visible(node, document):
                continue
            taxonomy, concept = _qname(node.get("name", ""), document.namespaces)
            if not _GAAP.fullmatch(taxonomy) or _CONCEPTS.get(concept) != _ROLE[metric]:
                continue
            context = document.contexts.get(node.get("contextRef", ""))
            dates, member = (None, None) if context is None else _period_context(context, document)
            cells.append((node, dates, member, concept))
        if not any(dates == expected for _, dates, _, _ in cells):
            continue
        if (
            tuple(member for _, _, member, _ in cells) != _MEMBERS
            or any(dates != expected for _, dates, _, _ in cells)
            or len({concept for _, _, _, concept in cells}) != 1
            or not _note_row_scope(row, tuple(node for node, _, _, _ in cells), metric, document)
        ):
            raise _UnsupportedFiling("unreconciled_adjustment")
        old, adjustment, new = (
            _note_cell(node, document, current, "us-gaap:" + concept)
            for node, _, _, concept in cells
        )
        if (
            old.value != previous.value
            or new.value != current.value
            or old.value + adjustment.value != new.value
        ):
            raise _UnsupportedFiling("unreconciled_adjustment")
        matches.append(RestatementReconciliation(previous=old, adjustment=adjustment, current=new))
    if len(matches) > 1:
        raise _UnsupportedFiling("ambiguous_reconciliation")
    return matches[0] if matches else None


def _changes(
    document: _Document,
    older: tuple[tuple[ContextFact, FilingSourceCell], ...],
    newer: tuple[tuple[ContextFact, FilingSourceCell], ...],
) -> tuple[RestatementChange, ...]:
    rows = _note_rows(document)
    changes = []
    with localcontext(Context(prec=80)):
        for metric in _METRICS:
            try:
                prior, previous = _operand(older, metric)
                revised, current = _operand(newer, metric)
                if prior.fact.fiscal_year != revised.fact.fiscal_year or (
                    previous.period_start,
                    previous.period_end,
                ) != (current.period_start, current.period_end):
                    raise _UnsupportedFiling("restatement_context_mismatch")
                reconciliation = _reconciliation(document, rows, metric, previous, current)
                if current.value != previous.value and reconciliation is None:
                    raise _UnsupportedFiling("unreconciled_adjustment")
                changes.append(
                    RestatementChange(
                        metric=metric,
                        status="compared",
                        previous=previous,
                        current=current,
                        delta=current.value - previous.value,
                        delta_unit="USD",
                        reconciliation=reconciliation,
                    )
                )
            except _UnsupportedFiling as exc:
                changes.append(
                    RestatementChange(metric=metric, status="abstained", reason=str(exc))
                )
    return tuple(changes)


def _source_cells(changes: tuple[RestatementChange, ...]) -> tuple[FilingSourceCell, ...]:
    cells: dict[str, FilingSourceCell] = {}
    for change in changes:
        note = change.reconciliation
        related = (note.previous, note.adjustment, note.current) if note is not None else ()
        for cell in (change.previous, change.current, *related):
            if cell is not None:
                cells[cell.fact_id] = cell
    return tuple(cells.values())


def compare_filing_restatement(
    root: str | Path, previous_accession: str, current_accession: str, *, as_of: datetime
) -> FilingRestatement:
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    if (
        not _ACCESSION.fullmatch(previous_accession)
        or not _ACCESSION.fullmatch(current_accession)
        or previous_accession == current_accession
    ):
        raise ValueError("two distinct SEC accessions are required")
    lake = Path(root).resolve()
    archived = tuple(
        row
        for row in read_artifact_ledger(lake / "normalized" / "artifact_ledger.jsonl")
        if row.source == "SEC_EDGAR" and row.artifact_type == "filing"
    )
    previous_rows = [row for row in archived if row.accession == previous_accession]
    current_rows = [row for row in archived if row.accession == current_accession]
    if len(previous_rows) != 1 or len(current_rows) != 1:
        raise PITArchiveError(
            "restatement accessions must identify two unambiguous archived filings"
        )
    previous, current = previous_rows[0], current_rows[0]
    try:
        if max(previous.available_at, current.available_at) > as_of:
            raise _UnsupportedFiling("input_after_cutoff")
        if previous.security_id != current.security_id:
            raise _UnsupportedFiling("issuer_mismatch")
        if (previous.form, current.form) != ("10-Q", "10-Q/A"):
            raise _UnsupportedFiling("unsupported_restatement_forms")
        if previous.period_end is None or previous.period_end != current.period_end:
            raise _UnsupportedFiling("reporting_period_mismatch")
        if (
            previous.accepted_at is None
            or current.accepted_at is None
            or previous.filed_at is None
            or current.filed_at is None
        ):
            raise _UnsupportedFiling("verified_acceptance_time_unavailable")
        if previous.accepted_at >= current.accepted_at or previous.filed_at > current.filed_at:
            raise _UnsupportedFiling("amendment_chronology_mismatch")
        report_end = previous.period_end.date()
        revised = _document(lake, current, report_end)
        linkage = _note_link(revised)
        if (
            linkage.period_end != report_end
            or linkage.original_filing_date != previous.filed_at.date()
        ):
            raise _UnsupportedFiling("unverified_amendment_linkage")
        candidates = {
            row.artifact_id
            for row in archived
            if row.security_id == previous.security_id
            and row.form == previous.form
            and row.period_end == previous.period_end
            and row.filed_at is not None
            and row.filed_at.date() == linkage.original_filing_date
            and row.available_at <= as_of
        }
        if candidates != {previous.artifact_id}:
            raise _UnsupportedFiling("ambiguous_amendment_linkage")
        _, original_url, _ = _source(lake, previous)
        original_period, older = _filing_cells(
            lake,
            previous,
            annual_comparisons=False,
            trade_note_receivables=False,
            restatement_primary=True,
        )
        revised_period, newer = _filing_cells(
            lake,
            current,
            annual_comparisons=False,
            trade_note_receivables=False,
            restatement_primary=True,
        )
        if original_period != revised_period:
            raise _UnsupportedFiling("restatement_context_mismatch")
    except _UnsupportedFiling as exc:
        return FilingRestatement(
            as_of=as_of,
            previous_accession=previous_accession,
            current_accession=current_accession,
            status="abstained",
            reason=str(exc),
            changes=tuple(
                RestatementChange(metric=metric, status="abstained", reason=str(exc))
                for metric in _METRICS
            ),
        )
    changes = _changes(revised, older, newer)
    compared = sum(change.status == "compared" for change in changes)
    return FilingRestatement(
        as_of=as_of,
        previous_accession=previous_accession,
        current_accession=current_accession,
        status="compared" if compared == len(changes) else "partial" if compared else "abstained",
        reason=None if compared else "no_verified_restatement_values",
        previous_vintage=_vintage(previous, original_url),
        current_vintage=_vintage(current, revised.url),
        linkage=linkage,
        changes=changes,
        source_cells=_source_cells(changes),
    )
