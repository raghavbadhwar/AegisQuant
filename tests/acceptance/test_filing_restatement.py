"""Independent acceptance for explicit, source-bound same-period corrections."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import httpx
import pytest

from aegis.harness.desk_evidence import filing_desk_packet
from aegis.harness.desk_source_receipt import (
    FilingToolRequest,
    filing_tool_receipt,
    verify_filing_tool_receipt,
)
from aegis.pit_data.filing_review import compare_archived_filings
from aegis.pit_data.sec import SecPITClient
from apps.terminal_api import create_app

_HERE = Path(__file__).parent
_ORIGINAL_CAPTURE = run_path(str(_HERE / "test_original_sec_primary.py"))
_MARKUP = run_path(str(_HERE.parent / "pit_data/test_filing_review.py"))
_ORIGINAL = "0000000001-25-000051"
_AMENDED = "0000000001-26-000052"
_ELIGIBLE = datetime(2026, 11, 11, tzinfo=UTC)
_ORIGINAL_ACCEPTANCE = "2025-11-12T19:42:31Z"
_AMENDMENT_ACCEPTANCE = "2026-11-10T21:39:55Z"
_TRANSFORM_2015 = "http://www.xbrl.org/inlineXBRL/transformation/2015-02-26"
_LINKAGE = (
    "This Amendment No. 1 on Form 10-Q/A (this “Amendment”) amends our Quarterly Report on "
    "Form 10-Q for the period ended September 30, 2025, which was originally filed with the "
    "Securities and Exchange Commission (the “SEC”) on November 12, 2025 (the “Original Filing”)."
)


def _fact(concept: str, anchor: str, value: str, context: str, transform: str) -> str:
    sign = ' sign="-"' if value.startswith("-") else ""
    content = value.removeprefix("-")
    return (
        f'<ix:nonFraction name="us-gaap:{concept}" id="{anchor}" unitRef="usd" '
        f'contextRef="{context}" format="{transform}" scale="3" decimals="-3"{sign}>'
        f"{content}</ix:nonFraction>"
    )


def _context(name: str, *, duration: bool, member: str | None = None) -> str:
    segment = ""
    if member:
        segment = (
            '<xbrli:segment><xbrldi:explicitMember dimension="srt:RestatementAxis">'
            f"srt:{member}</xbrldi:explicitMember></xbrli:segment>"
        )
    period = (
        "<xbrli:startDate>2025-07-01</xbrli:startDate><xbrli:endDate>2025-09-30</xbrli:endDate>"
        if duration
        else "<xbrli:instant>2025-09-30</xbrli:instant>"
    )
    return (
        f'<xbrli:context id="{name}"><xbrli:entity>'
        '<xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier>'
        f"{segment}</xbrli:entity><xbrli:period>{period}</xbrli:period></xbrli:context>"
    )


def _markup(*, amendment: bool, variant: str = "valid") -> bytes:
    title = "10-Q/A" if amendment else "10-Q"
    transform = (
        "ixt:not-a-transform" if amendment and variant == "transform" else "ixt:numdotdecimal"
    )
    caption = "Other current assets" if variant == "caption" else "Inventories, net"
    inventory = _fact(
        "InventoryNet",
        "inventory-main",
        "15,127" if amendment else "18,869",
        "instant",
        transform,
    )
    profit = _fact(
        "GrossProfit",
        "profit-main",
        "3,474" if amendment else "3,370",
        "quarter",
        transform,
    )
    sales = _fact(
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "sales-main",
        "14,597",
        "quarter",
        transform,
    )
    periods = _context("instant", duration=False) + _context("quarter", duration=True)
    notes = ""
    if amendment:
        linkage = _LINKAGE
        if variant == "bad_date":
            linkage = linkage.replace("November 12, 2025", "November 32, 2025")
        elif variant == "wrong_original_date":
            linkage = linkage.replace("November 12, 2025", "November 13, 2025")
        elif variant == "wrong_period":
            linkage = linkage.replace("September 30, 2025", "June 30, 2025")
        elif variant == "missing_link":
            linkage = "This Amendment reports certain changes for a previous quarter."
        for context, duration in (("instant", False), ("quarter", True)):
            for suffix, member in (
                ("prior", "ScenarioPreviouslyReportedMember"),
                ("adjustment", "RevisionOfPriorPeriodErrorCorrectionAdjustmentMember"),
            ):
                periods += _context(f"{context}-{suffix}", duration=duration, member=member)
        signed = "-3,743" if variant == "unreconciled" else "-3,742"
        note_row_inventory = tuple(
            _fact("InventoryNet", anchor, value, context, transform)
            for anchor, value, context in (
                ("inv-note-old", "18,869", "instant-prior"),
                ("inv-note-adjustment", signed, "instant-adjustment"),
                ("inv-note-new", "15,127", "instant"),
            )
        )
        note_row_profit = tuple(
            _fact("GrossProfit", anchor, value, context, transform)
            for anchor, value, context in (
                ("profit-note-old", "3,370", "quarter-prior"),
                ("profit-note-adjustment", "104", "quarter-adjustment"),
                ("profit-note-new", "3,474", "quarter"),
            )
        )
        inventory_cells = "".join(f"<td>{fact}</td>" for fact in note_row_inventory)
        profit_cells = "".join(f"<td>{fact}</td>" for fact in note_row_profit)
        note_start, note_end = (
            (
                '<ix:nonNumeric name="us-gaap:ErrorCorrectionTextBlock" id="error-note" '
                'contextRef="quarter" escape="true">',
                "</ix:nonNumeric>",
            )
            if variant != "untagged"
            else ("", "")
        )
        notes = f"""
<h2>EXPLANATORY NOTE</h2>
<p>{linkage}</p>
{note_start}
<h2>Note 3. Restatement of Previously Issued Financial Statements</h2>
<p>Consolidated Balance Sheets: September 30, 2025 (in thousands)</p>
<table>
<tr><td></td><td>As Previously Reported</td><td>Restatement Adjustment</td>
<td>As Restated</td></tr>
<tr><td>{caption}</td>{inventory_cells}</tr>
</table>
<p>Consolidated Statements of Operations: Three Months Ended September 30, 2025 (in thousands)</p>
<table>
<tr><td></td><td>As Previously Reported</td><td>Restatement Adjustment</td>
<td>As Restated</td></tr>
<tr><td>Gross profit</td>{profit_cells}</tr>
</table>
{note_end}
"""
    return f"""<html xmlns="http://www.w3.org/1999/xhtml"
 xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
 xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
 xmlns:iso4217="http://www.xbrl.org/2003/iso4217"
 xmlns:us-gaap="http://fasb.org/us-gaap/2025"
 xmlns:srt="http://fasb.org/srt/2025"
 xmlns:dei="http://xbrl.sec.gov/dei/2025"
 xmlns:ixt="{_TRANSFORM_2015}">
<body>
<ix:header><ix:hidden>
<ix:nonNumeric name="dei:DocumentFiscalYearFocus" contextRef="quarter">2025</ix:nonNumeric>
<ix:nonNumeric name="dei:DocumentFiscalPeriodFocus" contextRef="quarter">Q3</ix:nonNumeric>
<ix:nonNumeric name="dei:DocumentType" contextRef="quarter">{title}</ix:nonNumeric>
</ix:hidden><ix:resources>
{periods}
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
</ix:resources></ix:header>
<table>
<tr><td>{caption}</td><td>{inventory}</td></tr>
<tr><td>Total revenue</td><td>{sales}</td></tr>
<tr><td>Gross profit</td><td>{profit}</td></tr>
</table>
{notes}
</body></html>
""".encode()


def _submission(accession: str, *, amendment: bool, primary: bytes) -> bytes:
    file_date = "20261110" if amendment else "20251112"
    # SEC complete-submission header records America/New_York local time.
    acceptance = "20261110163955" if amendment else "20251112144231"
    form = "10-Q/A" if amendment else "10-Q"
    filename = "amended.htm" if amendment else "original.htm"
    header = f"""<SEC-DOCUMENT>{accession}.txt : {file_date}
<SEC-HEADER>{accession}.hdr.sgml : {file_date}
<ACCEPTANCE-DATETIME>{acceptance}
ACCESSION NUMBER:		{accession}
CONFORMED SUBMISSION TYPE:	{form}
PUBLIC DOCUMENT COUNT:		1
CONFORMED PERIOD OF REPORT:	20250930
FILED AS OF DATE:		{file_date}

FILER:

	COMPANY DATA:
		COMPANY CONFORMED NAME:			DEMO
		CENTRAL INDEX KEY:			0000000001

	FILING VALUES:
		FORM TYPE:		{form}
</SEC-HEADER>
<DOCUMENT>
<TYPE>{form}
<SEQUENCE>1
<FILENAME>{filename}
<DESCRIPTION>{form}
<TEXT>
<XBRL>
"""
    return header.encode() + primary + b"</XBRL>\n</TEXT>\n</DOCUMENT>\n</SEC-DOCUMENT>\n"


def _capture(root: Path, monkeypatch: pytest.MonkeyPatch, variant: str = "valid"):
    source = _ORIGINAL_CAPTURE["_Source"](_MARKUP["_fixture_markup"])
    listing = "https://data.sec.gov/submissions/CIK0000000001.json"
    payload = json.loads(source.bodies[listing])
    payload["filings"]["recent"] = {
        "accessionNumber": [_AMENDED, _ORIGINAL],
        "acceptanceDateTime": [_AMENDMENT_ACCEPTANCE, _ORIGINAL_ACCEPTANCE],
        "filingDate": ["2026-11-10", "2025-11-12"],
        "form": ["10-Q/A", "10-Q"],
        "primaryDocument": ["amended.htm", "original.htm"],
        "reportDate": ["2025-09-30", "2025-09-30"],
    }
    source.bodies[listing] = json.dumps(payload).encode()
    primaries = {}
    for accession, amendment in ((_ORIGINAL, False), (_AMENDED, True)):
        primary = _markup(amendment=amendment, variant=variant if amendment else "valid")
        primaries[accession] = primary
        source.bodies[_ORIGINAL_CAPTURE["_submission_url"](accession)] = _submission(
            accession, amendment=amendment, primary=primary
        )

    def fetch(_client: SecPITClient, url: str, media_type: str) -> bytes:
        return source.fetch(url, media_type)

    monkeypatch.setattr(SecPITClient, "_http_fetch", fetch)
    _ORIGINAL_CAPTURE["_ok"](_ORIGINAL_CAPTURE["_ingest"](root, original=True))
    return primaries


def _compare(root: Path, *, previous: str = _ORIGINAL, as_of: datetime = _ELIGIBLE):
    async def request():
        app = create_app(root / "state", archive=root, desk_archive_kind="synthetic")
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            response = await client.get(
                "/v1/filings/restatement",
                params={"previous": previous, "current": _AMENDED, "as_of": as_of.isoformat()},
            )
        assert response.status_code == 200, response.text
        return response.json()

    return asyncio.run(request())


def test_same_period_restatement_preserves_exact_operands_and_signed_note_adjustments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _capture(tmp_path, monkeypatch)
    report = _compare(tmp_path)
    assert report["status"] == "compared"
    assert (report["previous_accession"], report["current_accession"]) == (_ORIGINAL, _AMENDED)
    assert report["linkage"] is not None
    assert "November 12, 2025" in json.dumps(report["linkage"])
    expected = {
        "inventory_balance": ("18869000", "15127000", "-3742000", "#inventory-main"),
        "gross_profit": ("3370000", "3474000", "104000", "#profit-main"),
        "net_sales": ("14597000", "14597000", "0", "#sales-main"),
    }
    assert {change["metric"] for change in report["changes"]} == set(expected)
    for change in report["changes"]:
        before, after, delta, anchor = expected[change["metric"]]
        assert change["status"] == "compared"
        assert Decimal(change["previous"]["value"]) == Decimal(before)
        assert Decimal(change["current"]["value"]) == Decimal(after)
        assert Decimal(change["delta"]) == Decimal(delta)
        assert change["delta_unit"] == "USD"
        for key, accession, filename in (
            ("previous", _ORIGINAL, "original.htm"),
            ("current", _AMENDED, "amended.htm"),
        ):
            source = change[key]
            assert source["source_coordinate"] == anchor
            assert source["raw_content_hash"] == sha256(raw[accession]).hexdigest()
            assert source["source_url"] == _ORIGINAL_CAPTURE["_url"](accession, filename) + anchor
            assert source["period_end"] == "2025-09-30"
    changes = {change["metric"]: change for change in report["changes"]}
    for metric, anchor, delta in (
        ("inventory_balance", "#inv-note-adjustment", Decimal("-3742000")),
        ("gross_profit", "#profit-note-adjustment", Decimal("104000")),
    ):
        assert changes[metric]["reconciliation"] is not None
        (cell,) = [row for row in report["source_cells"] if row["source_coordinate"] == anchor]
        assert cell["accession"] == _AMENDED and Decimal(cell["value"]) == delta
        assert cell["raw_content_hash"] == sha256(raw[_AMENDED]).hexdigest()
    assert _compare(tmp_path) == report


def test_same_period_restatement_hides_future_amendment_and_does_not_change_yoy_or_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _capture(tmp_path, monkeypatch)
    too_early = _ELIGIBLE - timedelta(microseconds=1)
    early = _compare(tmp_path, as_of=too_early)
    assert early["status"] == "abstained" and early["reason"] == "input_after_cutoff"
    assert not early["source_cells"] and early["current_vintage"] is None
    assert early["linkage"] is None
    assert all(change["current"] is None for change in early["changes"])

    yearly = compare_archived_filings(tmp_path, _ORIGINAL, _AMENDED, as_of=_ELIGIBLE)
    assert all(change.status == "abstained" for change in yearly.changes)
    question = "What changed in this quarter?"
    for version in (
        "aegis-filing-source-tool-v1",
        "aegis-filing-source-tool-v2",
        "aegis-filing-source-tool-v3",
    ):
        packet = filing_desk_packet(
            tmp_path,
            _ORIGINAL,
            _AMENDED,
            as_of=_ELIGIBLE,
            question=question,
            dataset_kind="synthetic",
            annual_comparisons=version != "aegis-filing-source-tool-v1",
        )
        assert not packet.evidence
        request = FilingToolRequest(
            previous=_ORIGINAL,
            current=_AMENDED,
            as_of=_ELIGIBLE,
            question=question,
            dataset_kind="synthetic",
        )
        receipt = filing_tool_receipt(tmp_path, request, packet, schema_version=version)
        assert receipt is not None
        verify_filing_tool_receipt(tmp_path, packet, receipt, request.resumable_command_hash)


@pytest.mark.parametrize(
    "variant", ["bad_date", "wrong_original_date", "wrong_period", "missing_link"]
)
def test_amendment_title_cannot_replace_exact_verified_original_linkage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variant: str
) -> None:
    _capture(tmp_path, monkeypatch, variant)
    report = _compare(tmp_path)
    assert report["status"] == "abstained" and report["reason"]
    assert report["linkage"] is None
    assert not report["source_cells"]


def test_restated_values_cannot_be_paired_with_off_period_filing_of_same_issuer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _capture(tmp_path, monkeypatch)
    unrelated = "0000000001-25-000009"
    _MARKUP["_capture"](tmp_path, unrelated, 2025)
    report = _compare(tmp_path, previous=unrelated)
    assert report["status"] == "abstained" and report["reason"]
    assert report["linkage"] is None
    assert not report["source_cells"]


@pytest.mark.parametrize("variant", ["transform", "caption", "unreconciled"])
def test_unverified_adjustment_does_not_earn_note_reconciliation_credit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variant: str
) -> None:
    _capture(tmp_path, monkeypatch, variant)
    report = _compare(tmp_path)
    inventory = next(row for row in report["changes"] if row["metric"] == "inventory_balance")
    assert inventory["reconciliation"] is None
    assert not any(
        row["source_coordinate"] == "#inv-note-adjustment" for row in report["source_cells"]
    )
    if variant == "transform":
        assert all(
            row["status"] == "abstained" and row["delta"] is None for row in report["changes"]
        )
    elif variant == "caption":
        assert inventory["status"] == "abstained" and inventory["delta"] is None


def test_untagged_restatement_table_cannot_substitute_for_the_explicit_error_correction_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _capture(tmp_path, monkeypatch, "untagged")
    report = _compare(tmp_path)
    assert report["linkage"] is not None
    assert all(change["reconciliation"] is None for change in report["changes"])
    assert not any(
        cell["source_coordinate"] in {"#inv-note-adjustment", "#profit-note-adjustment"}
        for cell in report["source_cells"]
    )
