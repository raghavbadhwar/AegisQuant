"""Verify a narrowly sourced current trade receivables disclosure."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import pytest

from aegis.harness import desk_evidence
from aegis.harness.desk_evidence import filing_desk_packet
from aegis.harness.desk_source_receipt import (
    FilingToolRequest,
    filing_tool_receipt,
    verify_filing_tool_receipt,
)
from aegis.pit_data.filing_review import compare_archived_filings
from aegis.pit_data.sec import SecPITClient

_HERE = Path(__file__).parent
_ORIGINAL = run_path(str(_HERE / "test_original_sec_primary.py"))
_FIXTURE = run_path(str(_HERE.parent / "pit_data/test_filing_review.py"))
_OLD = _ORIGINAL["_OLD"]
_NEW = _ORIGINAL["_NEW"]
_CUTOFF = _ORIGINAL["_CUTOFF"]
_CONCEPT = "us-gaap:ContractWithCustomerReceivableAfterAllowanceForCreditLossCurrent"
_VALUES = {2024: "8,024", 2025: "8,354"}
_ANCHORS = {2024: "f-488", 2025: "f-482"}
_SCOPE = "Trade receivables from dealers and end users were $"
_DEFINITION = (
    "Trade receivables represent amounts due from dealers and end users for the sale of our "
    "products, and include amounts due from wholesale inventory financing provided by Cat "
    "Financial for a dealer's purchase of inventory. "
)
_REPORTING = (
    "We recognize trade receivables from dealers and end users in Receivables &#8211; trade "
    "and other and Long-term receivables &#8211; trade and other in the Consolidated Statement "
    "of Financial Position. "
)


def _markup(year: int, variant: str = "scoped") -> bytes:
    original = _FIXTURE["_fixture_markup"](
        year, omit_profit=False, trade_label="Receivables - trade and other"
    )
    label = _SCOPE
    definition = _DEFINITION
    topic = "RevenueRecognitionPolicyTextBlock"
    context = "instant"
    style = ""
    between = _REPORTING
    if variant == "other":
        label = "Other receivables from customers were $"
    elif variant == "long_term":
        label = "Long-term trade receivables from dealers and end users were $"
    elif variant == "separate_paragraph":
        between = "</span></div><div><span>"
    elif variant == "other_note":
        topic = "AccountsReceivableDisclosureTextBlock"
    elif variant == "no_financing_definition":
        definition = "Trade receivables arise from sales to dealers and end users. "
    elif variant == "segmented":
        context = "segment"
    elif variant == "hidden":
        style = ' style="display:none"'

    note = f"""
<ix:continuation id="note-continuation">
<ix:nonNumeric name="us-gaap:{topic}" contextRef="quarter" id="note" escape="true">
<div><span>Sales and revenue contract information</span></div>
<div{style}><span>{definition}{between}{label}<ix:nonFraction unitRef="usd"
 contextRef="{context}" decimals="-6" name="{_CONCEPT}" format="ixt:num-dot-decimal"
 scale="6" id="{_ANCHORS[year]}">{_VALUES[year]}</ix:nonFraction> million as of June 30,
 {year}. Long-term trade receivables from dealers and end users were $<ix:nonFraction
 unitRef="usd" contextRef="instant" decimals="-6"
 name="us-gaap:ContractWithCustomerReceivableAfterAllowanceForCreditLossNoncurrent"
 scale="6" id="long-term">682</ix:nonFraction> million as of June 30, {year}.
</span></div>
</ix:nonNumeric>
</ix:continuation>
""".encode()
    return original.replace(b"</body>", note + b"</body>", 1) + b"\n"


def _capture(root: Path, monkeypatch: pytest.MonkeyPatch, variant: str = "scoped"):
    source = _ORIGINAL["_Source"](_FIXTURE["_fixture_markup"])
    body_by_accession = {}
    for accession, year in ((_OLD, 2024), (_NEW, 2025)):
        primary = _markup(year, variant if year == 2025 else "scoped")
        body_by_accession[accession] = primary
        source.bodies[_ORIGINAL["_submission_url"](accession)] = _ORIGINAL["_submission"](
            accession, year, primary
        )

    def fetch(_client: SecPITClient, url: str, media_type: str) -> bytes:
        return source.fetch(url, media_type)

    monkeypatch.setattr(SecPITClient, "_http_fetch", fetch)
    _ORIGINAL["_ok"](_ORIGINAL["_ingest"](root, original=True))
    return body_by_accession


def _trade(report):
    return next(change for change in report.changes if change.metric == "net_trade_receivables")


def _packet(root: Path):
    return filing_desk_packet(
        root,
        _OLD,
        _NEW,
        as_of=_CUTOFF,
        question="How did current trade receivables change?",
        dataset_kind="archived",
    )


def test_current_trade_receivables_use_exact_visible_inline_revenue_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = _capture(tmp_path, monkeypatch)
    early = compare_archived_filings(
        tmp_path, _OLD, _NEW, as_of=_CUTOFF - timedelta(microseconds=1)
    )
    assert not early.source_cells
    assert _trade(early).reason == "input_after_cutoff"
    report = compare_archived_filings(tmp_path, _OLD, _NEW, as_of=_CUTOFF)
    trade = _trade(report)
    assert trade.status == "compared"
    assert trade.previous is not None and trade.previous.value == Decimal("8024000000")
    assert trade.current is not None and trade.current.value == Decimal("8354000000")
    assert trade.delta == Decimal("330000000") and trade.delta_unit == "USD"

    from_note = {cell.accession: cell for cell in report.source_cells if cell.concept == _CONCEPT}
    assert set(from_note) == {_OLD, _NEW}
    for accession, year in ((_OLD, 2024), (_NEW, 2025)):
        cell = from_note[accession]
        expected = _ORIGINAL["_url"](accession, f"demo-{year}.htm") + "#" + _ANCHORS[year]
        assert cell.source_url == expected
        assert cell.raw_content_hash == sha256(primary[accession]).hexdigest()
        assert cell.period_start is None and cell.period_end.isoformat() == f"{year}-06-30"

    packet = _packet(tmp_path)
    cited = {row.source_url for row in packet.evidence}
    assert all(cell.source_url in cited for cell in from_note.values())
    combined = " ".join(row.text.casefold() for row in packet.evidence)
    assert "excludes wholesale inventory financing" not in combined
    assert "excluding wholesale inventory financing" not in combined
    assert not any(url and url.endswith(("#receivables", "#long-term")) for url in cited)


@pytest.mark.parametrize(
    "variant",
    [
        "other",
        "long_term",
        "separate_paragraph",
        "other_note",
        "no_financing_definition",
        "segmented",
        "hidden",
    ],
)
def test_current_concept_with_unproven_note_scope_does_not_supply_trade_balance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variant: str
) -> None:
    _capture(tmp_path, monkeypatch, variant)
    compared = compare_archived_filings(tmp_path, _OLD, _NEW, as_of=_CUTOFF)
    trade = _trade(compared)
    assert trade.status == "abstained" and trade.delta is None
    assert not any(
        cell.accession == _NEW
        and cell.source_coordinate in {"#f-482", "#receivables", "#long-term"}
        for cell in compared.source_cells
    )
    assert [change.delta for change in compared.changes[:2]] == [
        Decimal("-3"),
        Decimal("20000"),
    ]


def test_prior_source_tool_versions_replay_original_note_omission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _capture(tmp_path, monkeypatch)

    def legacy_compared(*args, **kwargs):
        # This fixture's pinned base omitted both note facts but retained its
        # ordinary consolidated margin and inventory observations.
        current = compare_archived_filings(*args, **kwargs)
        changes = tuple(
            replace(
                change,
                status="abstained",
                reason="missing_input",
                previous=None,
                current=None,
                delta=None,
                delta_unit=None,
            )
            if change.metric == "net_trade_receivables"
            else change
            for change in current.changes
        )
        return current.model_copy(
            update={
                "changes": changes,
                "source_cells": tuple(
                    cell for cell in current.source_cells if cell.concept != _CONCEPT
                ),
                "observations": tuple(
                    row for row in current.observations if row.metric != "net_trade_receivables"
                ),
            }
        )

    with monkeypatch.context() as fixture:
        fixture.setattr(desk_evidence, "compare_archived_filings", legacy_compared)
        legacy = _packet(tmp_path)
    assert all(not (row.source_url or "").endswith(("#f-488", "#f-482")) for row in legacy.evidence)
    request = FilingToolRequest(
        previous=_OLD,
        current=_NEW,
        as_of=legacy.as_of,
        question=legacy.question,
        dataset_kind="archived",
    )
    for version in ("aegis-filing-source-tool-v1", "aegis-filing-source-tool-v2"):
        original = filing_tool_receipt(tmp_path, request, legacy, schema_version=version)
        assert original is not None
        verify_filing_tool_receipt(tmp_path, legacy, original, request.resumable_command_hash)

    fresh = _packet(tmp_path)
    assert fresh != legacy
    receipt = filing_tool_receipt(tmp_path, request, fresh)
    assert receipt is not None and receipt.schema_version == "aegis-filing-source-tool-v3"
    verify_filing_tool_receipt(tmp_path, fresh, receipt, request.resumable_command_hash)
