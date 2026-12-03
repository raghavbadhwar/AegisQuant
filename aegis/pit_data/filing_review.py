"""Source-linked fiscal period comparison of two archived SEC primary filings."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote
from xml.etree import ElementTree as ET

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from aegis.contracts import FilingFact, RawDocumentReceipt, canonical_sha256

from .archive import PITArchiveError, read_artifact_ledger
from .filing_change import (
    _ANNUAL_FORMS,
    _CONCEPTS,
    _FISCAL_QUARTERS,
    _INPUTS,
    _SUPPORTED_FORMS,
    TRADE_NOTE_CONCEPT,
    TRADE_NOTE_LABEL,
    ContextFact,
    FiscalPeriod,
    Metric,
    MetricChange,
    Observation,
    _annual_window,
    _observation,
    _Unsupported,
    compare_filing_metric,
)
from .models import PITArtifact
from .sec_original import has_original_primary, verify_original_primary

_XBRLI = "{http://www.xbrl.org/2003/instance}"
_INLINE = ("{http://www.xbrl.org/2013/inlineXBRL}", "{http://www.xbrl.org/2008/inlineXBRL}")
_HTML = "{http://www.w3.org/1999/xhtml}"
_GAAP = re.compile(r"https?://fasb\.org/us-gaap/\d{4}(?:-\d{2}-\d{2})?")
_DEI = re.compile(r"https?://xbrl\.sec\.gov/dei/\d{4}(?:-\d{2}-\d{2})?")
_TRANSFORM = re.compile(r"https?://www\.(?:xbrl\.org|sec\.gov)/inlineXBRL/transformation/.+")
_ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
_ANCHOR = re.compile(r"[A-Za-z0-9_.:-]+")
_NUMBER = re.compile(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?")
_HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)
_FINANCE_SCOPE = re.compile(r"\b(?:finance|financing)\b", re.I)
_FINANCE_EXCLUSION = re.compile(
    r"(?P<caption>\breceivables?\b(?:(?:\s*,\s*|\s+)net\b)?)"
    r"(?:\s*(?P<parenthesis>\()\s*|\s*,\s*|\s+)"
    r"exclud(?:es|ing)\s+(?:finance|financing)\s+receivables\b"
    r"(?(parenthesis)\s*\))(?:\s*,\s*net)?\s*$",
    re.I,
)
_TRADE_NOTE_PREFIX = re.compile(
    r"Trade receivables represent amounts due from dealers and end users "
    r"for the sale of our products, "
    r"and include amounts due from wholesale inventory financing"
    r"(?: provided by [A-Za-z][A-Za-z &-]{0,59} for a dealer['\u2019]s purchase of inventory)?\. "
    r"(?:We recognize trade receivables from dealers and end users in Receivables "
    r"[\u2013\u2014-] trade and other and Long-term receivables [\u2013\u2014-] trade and other "
    r"in the Consolidated Statement of Financial Position\. )?"
    r"Trade receivables from dealers and end users were \$",
    re.I,
)
_TRADE_NOTE_AMOUNT_SUFFIX = re.compile(
    r"^ million(?P<additional>(?:(?:,| and|, and) \$[0-9][0-9,]*(?:\.[0-9]+)? million){0,7})"
    r" as of (?P<dates>[A-Za-z0-9 ,]{5,180})\.",
    re.I,
)
_TRADE_NOTE_DATE = re.compile(r"([A-Za-z]+) ([0-9]{1,2}), ([0-9]{4})")
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_NOTE_FACT_MARKER = "\0"
_METRICS: tuple[Metric, ...] = ("gross_margin_pct", "inventory_balance", "net_trade_receivables")
FilingSide = Literal["previous", "current"]


class FilingSourceCell(BaseModel):
    """A numeric cell whose source anchor exists in the hash-verified filing."""

    model_config = ConfigDict(frozen=True)

    fact_id: str
    artifact_id: str
    accession: str
    concept: str
    label: str
    value: Decimal
    unit: str
    period_start: date | None
    period_end: date
    raw_content_hash: str
    source_coordinate: str
    source_url: str


class FilingMetricObservation(BaseModel):
    """An eligible single-filing observation independent of change comparability."""

    model_config = ConfigDict(frozen=True)

    metric: Metric
    side: FilingSide
    observation: Observation


class FilingComparison(BaseModel):
    """Consolidated fiscal-period changes and their exact source cells."""

    model_config = ConfigDict(frozen=True)

    as_of: AwareDatetime
    previous_accession: str
    current_accession: str
    changes: tuple[MetricChange, ...]
    source_cells: tuple[FilingSourceCell, ...]
    observations: tuple[FilingMetricObservation, ...] = ()


class _UnsupportedFiling(ValueError):
    pass


def _source(lake: Path, artifact: PITArtifact) -> tuple[bytes, str, str]:
    cik = str(artifact.metadata.get("cik", ""))
    document = str(artifact.metadata.get("primary_document", ""))
    accession = artifact.accession or ""
    if not (
        re.fullmatch(r"\d{10}", cik)
        and _ACCESSION.fullmatch(accession)
        and artifact.security_id == f"sec:{cik}"
        and artifact.artifact_id == f"sec:{cik}:{accession}"
        and artifact.source_record_id == accession
        and document
    ):
        raise PITArchiveError("filing ledger identity does not match its accession and SEC issuer")
    compact = accession.replace("-", "")
    archive_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{compact}/"
    expected_url = archive_url + quote(document, safe="")
    if has_original_primary(artifact):
        return verify_original_primary(lake, artifact), expected_url, cik
    name = Path(artifact.raw_path).name
    if name not in {f"{artifact.sha256}.html", f"{artifact.sha256}.txt"}:
        raise PITArchiveError("filing raw path does not match the recorded hash")
    raw = (lake / "raw").resolve()
    body_path = (raw / artifact.sha256[:2] / name).resolve()
    if not body_path.is_relative_to(raw):
        raise PITArchiveError("filing raw path leaves the archive")
    try:
        body = body_path.read_bytes()
        receipts = tuple(
            RawDocumentReceipt.model_validate_json(path.read_bytes())
            for path in body_path.parent.glob(f"{artifact.sha256}.filing-{accession}.*.json")
            if path.resolve().is_relative_to(raw)
        )
    except (OSError, ValidationError) as exc:
        raise PITArchiveError(f"cannot read captured source for filing {accession}") from exc
    if hashlib.sha256(body).hexdigest() != artifact.sha256:
        raise PITArchiveError(f"captured filing hash mismatch: {accession}")
    if not any(
        receipt.source_id == "sec-edgar"
        and receipt.request_id == f"filing-{accession}"
        and receipt.url == expected_url
        and receipt.content_hash == artifact.sha256
        and receipt.byte_length == len(body)
        and Path(receipt.raw_uri).name == name
        for receipt in receipts
    ):
        raise _UnsupportedFiling("primary_filing_source_unavailable")
    return body, expected_url, cik


class _NamespaceTreeBuilder(ET.TreeBuilder):
    def __init__(self) -> None:
        super().__init__()
        self.namespaces: dict[str, str] = {}

    def start_ns(self, prefix: str, uri: str) -> None:
        previous = self.namespaces.get(prefix)
        self.namespaces[prefix] = uri if previous in {None, uri} else ""


def _tree(body: bytes) -> tuple[ET.Element, dict[str, str]]:
    # External or internal DTDs are unnecessary for this narrow Inline XBRL parser.
    try:
        markup = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _UnsupportedFiling("inline_xbrl_unavailable") from exc
    without_html_doctype = re.sub(r"<!DOCTYPE\s+html\s*>", "", markup, flags=re.I)
    if re.search(r"<!DOCTYPE|<!ENTITY", without_html_doctype, re.I):
        raise _UnsupportedFiling("unsupported_filing_declaration")
    builder = _NamespaceTreeBuilder()
    try:
        parser = ET.XMLParser(target=builder)
        parser.feed(markup)
        root = parser.close()
    except ET.ParseError as exc:
        raise _UnsupportedFiling("inline_xbrl_unavailable") from exc
    if not isinstance(root, ET.Element):
        raise _UnsupportedFiling("inline_xbrl_unavailable")
    return root, builder.namespaces


def _qname(value: str, namespaces: dict[str, str]) -> tuple[str, str]:
    prefix, separator, local = value.partition(":")
    return (namespaces.get(prefix, ""), local) if separator else ("", prefix)


def _fiscal_focus(
    root: ET.Element,
    namespaces: dict[str, str],
    contexts: dict[str, tuple[date | None, date]],
    form: str,
    *,
    annual_comparisons: bool,
) -> tuple[int, FiscalPeriod, date | None]:
    focus: dict[str, set[tuple[str, str]]] = {}
    for node in root.iter():
        if node.tag not in {f"{prefix}nonNumeric" for prefix in _INLINE}:
            continue
        namespace, name = _qname(node.get("name", ""), namespaces)
        if _DEI.fullmatch(namespace) and name in {
            "DocumentFiscalYearFocus",
            "DocumentFiscalPeriodFocus",
        }:
            focus.setdefault(name, set()).add(
                ("".join(node.itertext()).strip(), node.get("contextRef", ""))
            )
    year_focus = focus.get("DocumentFiscalYearFocus", set())
    period_focus = focus.get("DocumentFiscalPeriodFocus", set())
    years = {value for value, _ in year_focus}
    periods = {value for value, _ in period_focus}
    if len(years) != 1 or len(periods) != 1:
        raise _UnsupportedFiling("fiscal_quarter_unavailable")
    year = next(iter(years))
    period = next(iter(periods))
    if not re.fullmatch(r"(?:19|20|21)\d{2}", year):
        raise _UnsupportedFiling("fiscal_quarter_unavailable")
    if period in _FISCAL_QUARTERS:
        return int(year), cast(FiscalPeriod, period), None
    if period != "FY" or not annual_comparisons:
        raise _UnsupportedFiling("fiscal_quarter_unavailable")
    if form not in _ANNUAL_FORMS:
        raise _UnsupportedFiling("fiscal_year_requires_annual_filing")
    references = {reference for _, reference in year_focus | period_focus}
    if not references <= contexts.keys():
        raise _UnsupportedFiling("fiscal_year_window_unavailable")
    windows = {contexts[reference] for reference in references}
    if len(windows) != 1:
        raise _UnsupportedFiling("fiscal_year_window_unavailable")
    start, end = next(iter(windows))
    if not _annual_window(start, end):
        raise _UnsupportedFiling("fiscal_year_window_unavailable")
    return int(year), "FY", start


def _context(node: ET.Element, cik: str, report_end: date) -> tuple[date | None, date] | None:
    entity = node.find(f"{_XBRLI}entity")
    period = node.find(f"{_XBRLI}period")
    if entity is None or period is None or any(item.tag.endswith("}scenario") for item in node):
        return None
    identifier = entity.find(f"{_XBRLI}identifier")
    if identifier is None or any(child is not identifier for child in entity):
        return None
    reported_cik = (identifier.text or "").strip().zfill(10)
    if identifier.get("scheme") != "http://www.sec.gov/CIK" or reported_cik != cik:
        return None
    instant = period.findtext(f"{_XBRLI}instant")
    start = period.findtext(f"{_XBRLI}startDate")
    end = period.findtext(f"{_XBRLI}endDate")
    try:
        if len(period) == 1 and instant and date.fromisoformat(instant) == report_end:
            return None, report_end
        if len(period) == 2 and start and end and date.fromisoformat(end) == report_end:
            period_start = date.fromisoformat(start)
            if period_start <= report_end:
                return period_start, report_end
    except ValueError:
        return None
    return None


def _hidden(node: ET.Element) -> bool:
    return (
        any(node.tag == f"{prefix}hidden" for prefix in _INLINE)
        or "hidden" in node.attrib
        or _HIDDEN.search(node.get("style", "")) is not None
    )


def _table_label(
    node: ET.Element, parents: dict[ET.Element, ET.Element], *, strict_caption: bool = False
) -> str | None:
    row: ET.Element | None = None
    cell_seen = False
    ancestor: ET.Element | None = node
    while ancestor is not None:
        if _hidden(ancestor):
            return None
        if ancestor.tag in {f"{_HTML}td", f"{_HTML}th"}:
            cell_seen = True
        if row is None and cell_seen and ancestor.tag == f"{_HTML}tr":
            row = ancestor
        ancestor = parents.get(ancestor)
    if row is None:
        return None
    caption = next(
        (
            (sibling, text)
            for sibling in row
            if sibling.tag in {f"{_HTML}td", f"{_HTML}th"}
            and (text := " ".join("".join(sibling.itertext()).split()))
        ),
        None,
    )
    if caption is None:
        return ""
    if strict_caption and any(_hidden(child) for child in caption[0].iter()):
        return None
    return caption[1]


def _visible_note_text(paragraph: ET.Element, fact: ET.Element) -> str:
    pending: list[ET.Element | str] = [paragraph]
    parts: list[str] = []
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            parts.append(item)
        elif item is fact:
            parts.append(_NOTE_FACT_MARKER)
        elif not _hidden(item):
            parts.append(item.text or "")
            for child in reversed(item):
                pending.extend((child.tail or "", child))
    return " ".join("".join(parts).split())


def _trade_note_label(
    node: ET.Element,
    parents: dict[ET.Element, ET.Element],
    namespaces: dict[str, str],
    report_end: date,
) -> str | None:
    paragraph = None
    policy_block = False
    ancestor: ET.Element | None = node
    while ancestor is not None:
        if _hidden(ancestor) or ancestor.tag == f"{_HTML}table":
            return None
        if paragraph is None and ancestor.tag in {f"{_HTML}p", f"{_HTML}div"}:
            paragraph = ancestor
        if ancestor.tag in {f"{prefix}nonNumeric" for prefix in _INLINE}:
            namespace, concept = _qname(ancestor.get("name", ""), namespaces)
            if (
                paragraph is not None
                and _GAAP.fullmatch(namespace)
                and concept == "RevenueRecognitionPolicyTextBlock"
            ):
                policy_block = True
        ancestor = parents.get(ancestor)
    if paragraph is None or not policy_block or len(node) or node.get("scale") != "6":
        return None
    before, marker, after = _visible_note_text(paragraph, node).partition(_NOTE_FACT_MARKER)
    if not marker or not _TRADE_NOTE_PREFIX.fullmatch(before):
        return None
    reported = _TRADE_NOTE_AMOUNT_SUFFIX.match(after)
    if reported is None:
        return None
    dates_text = reported["dates"]
    dates = tuple(_TRADE_NOTE_DATE.finditer(dates_text))
    count = reported["additional"].count("$") + 1
    if (
        len(dates) != count
        or dates[0].start() != 0
        or dates_text[dates[-1].end() :].lower() != (", respectively" if count > 1 else "")
        or any(
            dates_text[left.end() : right.start()].lower() not in {", ", " and ", ", and "}
            for left, right in pairwise(dates)
        )
    ):
        return None
    month, day, year = dates[0].groups()
    if (month.casefold(), int(day), int(year)) != (
        _MONTH_NAMES[report_end.month - 1].casefold(),
        report_end.day,
        report_end.year,
    ):
        return None
    return TRADE_NOTE_LABEL


def _value(
    node: ET.Element, namespaces: dict[str, str], *, allow_2015_numdotdecimal: bool = False
) -> Decimal | None:
    text = "".join(node.itertext()).strip()
    transform = node.get("format", "")
    namespace, number_format = _qname(transform, namespaces)
    if (
        allow_2015_numdotdecimal
        and namespace == "http://www.xbrl.org/inlineXBRL/transformation/2015-02-26"
        and number_format == "numdotdecimal"
    ):
        if not text.isascii():
            return None
        number_format = "num-dot-decimal"
    elif transform and not _TRANSFORM.fullmatch(namespace):
        return None
    zero_display = {"\u2013", "\u2014", "-", "0"}
    if number_format in {"num-zero", "zerodash", "fixed-zero"} and text in zero_display:
        text = "0"
    elif number_format not in {"num-dot-decimal", "numcommadot", ""}:
        return None
    scale = node.get("scale", "0")
    sign = node.get("sign", "")
    if (
        len(text) > 40
        or not _NUMBER.fullmatch(text)
        or not re.fullmatch(r"-?\d{1,2}", scale)
        or not -12 <= int(scale) <= 12
        or sign not in {"", "-"}
    ):
        return None
    return Decimal(f"{sign}{text.replace(',', '')}e{scale}")


def _is_error_correction_note(node: ET.Element, namespaces: dict[str, str]) -> bool:
    if node.tag not in {f"{prefix}nonNumeric" for prefix in _INLINE}:
        return False
    namespace, name = _qname(node.get("name", ""), namespaces)
    return name == "ErrorCorrectionTextBlock" and _GAAP.fullmatch(namespace) is not None


def _filing_cells(
    lake: Path,
    artifact: PITArtifact,
    *,
    annual_comparisons: bool,
    trade_note_receivables: bool,
    restatement_primary: bool = False,
) -> tuple[FiscalPeriod, tuple[tuple[ContextFact, FilingSourceCell], ...]]:
    filed_at = artifact.filed_at
    accepted_at = artifact.accepted_at
    accession = artifact.accession
    form = artifact.form
    if filed_at is None or accepted_at is None:
        raise _UnsupportedFiling("verified_acceptance_time_unavailable")
    if artifact.period_end is None or not accession or form not in _SUPPORTED_FORMS:
        raise _UnsupportedFiling("quarterly_filing_metadata_unavailable")
    body, url, cik = _source(lake, artifact)
    root, namespaces = _tree(body)
    report_end = artifact.period_end.date()
    parent_of = {child: node for node in root.iter() for child in node}
    multiplicity = Counter(node.get("id") for node in root.iter())
    contexts: dict[str, tuple[date | None, date]] = {}
    units: set[str] = set()
    for node in root.iter():
        node_id = node.get("id", "")
        if not node_id or multiplicity[node_id] != 1:
            continue
        if node.tag == f"{_XBRLI}context":
            period = _context(node, cik, report_end)
            if period is not None:
                contexts[node_id] = period
        elif node.tag == f"{_XBRLI}unit" and len(node) == 1:
            currency = node.findtext(f"{_XBRLI}measure", "")
            if _qname(currency, namespaces) == ("http://www.xbrl.org/2003/iso4217", "USD"):
                units.add(node_id)
    year, fiscal_period, annual_start = _fiscal_focus(
        root, namespaces, contexts, form, annual_comparisons=annual_comparisons
    )
    # Restatement sources cite the statement cells and the correcting note
    # separately. The note can repeat the same restated value with another ID.
    note_cells = (
        {
            cell
            for section in root.iter()
            if _is_error_correction_note(section, namespaces)
            for cell in section.iter()
        }
        if restatement_primary
        else set()
    )

    output: dict[
        tuple[str, date | None, date, Decimal, bool], tuple[ContextFact, FilingSourceCell]
    ] = {}
    candidates = sorted(
        (
            node
            for node in root.iter()
            if node.tag in {f"{prefix}nonFraction" for prefix in _INLINE}
        ),
        key=lambda node: node.get("id", ""),
    )
    for node in candidates:
        anchor = node.get("id", "")
        if (
            node in note_cells
            or not _ANCHOR.fullmatch(anchor)
            or multiplicity[anchor] != 1
            or node.get("unitRef") not in units
        ):
            continue
        taxonomy, concept = _qname(node.get("name", ""), namespaces)
        period = contexts.get(node.get("contextRef", ""))
        if not _GAAP.fullmatch(taxonomy) or concept not in _CONCEPTS or period is None:
            continue
        start, end = period
        trade_note_scope = concept == TRADE_NOTE_CONCEPT
        if trade_note_scope:
            if not trade_note_receivables or start is not None:
                continue
            label = _trade_note_label(node, parent_of, namespaces, end)
        else:
            label = _table_label(node, parent_of, strict_caption=restatement_primary)
            if restatement_primary and any(_hidden(child) for child in node.iter()):
                continue
        value = _value(node, namespaces, allow_2015_numdotdecimal=restatement_primary)
        if label is None or value is None:
            continue
        # The taxonomy concept alone cannot establish a separately reported trade balance.
        if concept == "AccountsReceivableNetCurrent" and (
            not re.search(r"\btrade\b", label, re.I)
            or re.search(r"\bother\b|\bnon[- ]trade\b", label, re.I)
            or _FINANCE_SCOPE.search(_FINANCE_EXCLUSION.sub(r"\g<caption>", label))
        ):
            continue
        # The same annual total may be tagged with multiple canonical revenue
        # aliases. A conflicting value still reaches the ambiguity check.
        role = _CONCEPTS[concept] if fiscal_period == "FY" else concept
        key = (role, start, end, value, trade_note_scope)
        if key in output:
            continue
        coordinate = "#" + anchor
        fact_id = canonical_sha256([artifact.artifact_id, artifact.sha256, coordinate])
        tagged = "us-gaap:" + concept
        fact = FilingFact(
            fact_id=fact_id,
            ticker=artifact.entity_id,
            concept=tagged,
            value=value,
            unit="USD",
            period_start=start,
            period_end=end,
            fiscal_year=year,
            fiscal_period=fiscal_period,
            form=form,
            accession_number=accession,
            filed_at=filed_at,
            accepted_at=accepted_at,
            available_at=artifact.available_at,
            source_coordinate=coordinate,
            raw_content_hash=artifact.sha256,
            revision=0,
        )
        output[key] = (
            ContextFact(
                fact,
                f"sec:{cik}",
                (),
                fiscal_year_start=annual_start,
                verified_trade_note_scope=trade_note_scope,
            ),
            FilingSourceCell(
                fact_id=fact_id,
                artifact_id=artifact.artifact_id,
                accession=accession,
                concept=tagged,
                label=label,
                value=value,
                unit="USD",
                period_start=start,
                period_end=end,
                raw_content_hash=artifact.sha256,
                source_coordinate=coordinate,
                source_url=url + coordinate,
            ),
        )
    return fiscal_period, tuple(output.values())


def _metric_facts(
    cells: tuple[tuple[ContextFact, FilingSourceCell], ...], metric: Metric
) -> tuple[ContextFact, ...]:
    inputs = _INPUTS[metric]
    return tuple(
        context
        for context, _ in cells
        if _CONCEPTS[context.fact.concept.removeprefix("us-gaap:")] in inputs
        and _metric_period_matches(context, metric)
    )


def _metric_period_matches(context: ContextFact, metric: Metric) -> bool:
    fact = context.fact
    start = fact.period_start
    if metric != "gross_margin_pct":
        return start is None
    if start is None:
        return False
    if fact.fiscal_period == "FY":
        return start == context.fiscal_year_start
    return 84 <= (fact.period_end - start).days + 1 <= 98


def compare_archived_filings(
    root: str | Path,
    previous_accession: str,
    current_accession: str,
    *,
    as_of: datetime,
    annual_comparisons: bool = True,
    trade_note_receivables: bool = True,
) -> FilingComparison:
    """Reopen two filings offline and compare eligible consolidated fiscal periods."""
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    if not (
        _ACCESSION.fullmatch(previous_accession)
        and _ACCESSION.fullmatch(current_accession)
        and previous_accession != current_accession
    ):
        raise ValueError("two distinct SEC accessions are required")
    lake = Path(root).resolve()
    artifacts: dict[str, PITArtifact] = {}
    for row in read_artifact_ledger(lake / "normalized" / "artifact_ledger.jsonl"):
        accession = row.accession
        if (
            accession is None
            or accession not in {previous_accession, current_accession}
            or row.source != "SEC_EDGAR"
            or row.artifact_type != "filing"
        ):
            continue
        if accession in artifacts:
            raise PITArchiveError(f"filing accession is ambiguous in the archive: {accession}")
        artifacts[accession] = row
    try:
        previous = artifacts[previous_accession]
        current = artifacts[current_accession]
    except KeyError as exc:
        raise PITArchiveError(f"filing accession not found in the archive: {exc.args[0]}") from exc
    sources: tuple[FilingSourceCell, ...] = ()
    observations: list[FilingMetricObservation] = []
    try:
        if max(previous.available_at, current.available_at) > as_of:
            raise _UnsupportedFiling("input_after_cutoff")
        if previous.security_id != current.security_id:
            raise _UnsupportedFiling("issuer_mismatch")
        old_period, older = _filing_cells(
            lake,
            previous,
            annual_comparisons=annual_comparisons,
            trade_note_receivables=trade_note_receivables,
        )
        new_period, newer = _filing_cells(
            lake,
            current,
            annual_comparisons=annual_comparisons,
            trade_note_receivables=trade_note_receivables,
        )
        if (old_period == "FY") != (new_period == "FY"):
            raise _UnsupportedFiling("mixed_fiscal_period_basis")
        compared = []
        for metric in _METRICS:
            prior_facts = _metric_facts(older, metric)
            current_facts = _metric_facts(newer, metric)
            change = compare_filing_metric(metric, prior_facts, current_facts, as_of=as_of)
            compared.append(change)
            if change.previous is not None and change.current is not None:
                observations.extend(
                    (
                        FilingMetricObservation(
                            metric=metric, side="previous", observation=change.previous
                        ),
                        FilingMetricObservation(
                            metric=metric, side="current", observation=change.current
                        ),
                    )
                )
                continue
            sides: tuple[tuple[FilingSide, tuple[ContextFact, ...]], ...] = (
                ("previous", prior_facts),
                ("current", current_facts),
            )
            for side, facts in sides:
                try:
                    observed = _observation(metric, facts, as_of)
                except _Unsupported:
                    continue
                observations.append(
                    FilingMetricObservation(metric=metric, side=side, observation=observed)
                )
        changes = tuple(compared)
        used = {fact_id for eligible in observations for fact_id in eligible.observation.source_ids}
        sources = tuple(cell for _, cell in (*older, *newer) if cell.fact_id in used)
    except _UnsupportedFiling as exc:
        changes = tuple(
            MetricChange(metric, as_of, "abstained", reason=str(exc)) for metric in _METRICS
        )
    return FilingComparison(
        as_of=as_of,
        previous_accession=previous_accession,
        current_accession=current_accession,
        changes=changes,
        source_cells=sources,
        observations=tuple(observations),
    )
