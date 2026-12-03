"""Audit annual comparisons against independently constructed period distractors."""

from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import pytest

from aegis.harness.desk_contracts import DeskPacket
from aegis.harness.model_desk import DeskReceipt
from aegis.pit_data.filing_review import compare_archived_filings
from aegis.pit_data.sec import SecPITClient
from apps import terminal_desk

_HERE = Path(__file__).parent
_FIXTURE = run_path(str(_HERE.parent / "pit_data/test_filing_review.py"))
_SEC = run_path(str(_HERE / "test_original_sec_primary.py"))
_OLD = _SEC["_OLD"]
_NEW = _SEC["_NEW"]
_CUTOFF = _SEC["_CUTOFF"]
_QUARTER = "0000000001-24-000009"


def _annual_markup(year: int, *, include_full_year: bool) -> bytes:
    # Keep the preexisting April to June quarter and January to June YTD contexts.
    # Both close on the same date as the non-calendar, July to June fiscal year.
    quarterly = _FIXTURE["_fixture_markup"](
        year, omit_profit=False, trade_label="Trade receivables, net"
    ).replace(
        b'contextRef="quarter">Q2</ix:nonNumeric>', b'contextRef="quarter">FY</ix:nonNumeric>'
    )
    quarterly = quarterly.replace(
        b'name="dei:DocumentFiscalYearFocus" contextRef="quarter"',
        b'name="dei:DocumentFiscalYearFocus" contextRef="annual"',
    ).replace(
        b'name="dei:DocumentFiscalPeriodFocus" contextRef="quarter"',
        b'name="dei:DocumentFiscalPeriodFocus" contextRef="annual"',
    )
    fy_start = year - 1
    context = f"""<xbrli:context id="annual">
  <xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier>
  </xbrli:entity><xbrli:period><xbrli:startDate>{fy_start}-07-01</xbrli:startDate>
  <xbrli:endDate>{year}-06-30</xbrli:endDate></xbrli:period>
</xbrli:context>""".encode()
    quarterly = quarterly.replace(b"</ix:resources>", context + b"</ix:resources>", 1)
    ytd_profit = b"""
<tr><td>YTD gross profit</td><td><ix:nonFraction id="ytd-gross"
 name="us-gaap:GrossProfit" unitRef="usd" contextRef="ytd" scale="3">2000</ix:nonFraction></td></tr>
"""
    sales, gross = (4000, 1400) if year == 2024 else (5000, 2000)
    annual = f"""
<tr><td>Annual net sales</td><td><ix:nonFraction id="fy-sales"
 name="us-gaap:Revenues" unitRef="usd" contextRef="annual" scale="3">{sales}
</ix:nonFraction></td></tr>
<tr><td>Annual gross profit</td><td><ix:nonFraction id="fy-gross"
 name="us-gaap:GrossProfit" unitRef="usd" contextRef="annual" scale="3">{gross}
</ix:nonFraction></td></tr>
""".encode()
    return (
        quarterly.replace(
            b"</table>", ytd_profit + (annual if include_full_year else b"") + b"</table>", 1
        )
        + b"\n"
    )


def _capture_annual(
    archive: Path, monkeypatch: pytest.MonkeyPatch, *, include_current_full_year: bool = True
) -> dict[str, bytes]:
    source = _SEC["_Source"](_FIXTURE["_fixture_markup"])
    listing = "https://data.sec.gov/submissions/CIK0000000001.json"
    payload = json.loads(source.bodies[listing])
    payload["filings"]["recent"]["form"] = ["10-K", "10-K"]
    source.bodies[listing] = json.dumps(payload).encode()
    primaries = {}
    for accession, year in ((_OLD, 2024), (_NEW, 2025)):
        markup = _annual_markup(year, include_full_year=year == 2024 or include_current_full_year)
        primaries[accession] = markup
        url = _SEC["_submission_url"](accession)
        source.bodies[url] = _SEC["_submission"](accession, year, markup).replace(b"10-Q", b"10-K")

    def fetch(_client: SecPITClient, url: str, media_type: str) -> bytes:
        return source.fetch(url, media_type)

    monkeypatch.setattr(SecPITClient, "_http_fetch", fetch)
    _SEC["_ok"](_SEC["_ingest"](archive, original=True))
    assert all(
        source.urls.count(_SEC["_submission_url"](accession)) == 1 for accession in primaries
    )
    return primaries


def test_original_10k_annual_margin_uses_full_noncalendar_year_and_exact_citations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _capture_annual(tmp_path, monkeypatch)
    early = compare_archived_filings(
        tmp_path, _OLD, _NEW, as_of=_CUTOFF - timedelta(microseconds=1)
    )
    assert {change.reason for change in early.changes} == {"input_after_cutoff"}
    assert not early.source_cells

    report = compare_archived_filings(tmp_path, _OLD, _NEW, as_of=_CUTOFF)
    assert [change.status for change in report.changes] == ["compared"] * 3
    assert [change.delta for change in report.changes] == [
        Decimal("5"),
        Decimal("20000"),
        Decimal("2.74"),
    ]
    margin = report.changes[0]
    assert margin.delta_unit == "percentage_points"
    assert margin.previous is not None and margin.current is not None
    assert (
        margin.previous.start,
        margin.previous.end,
        margin.previous.value,
    ) == (date(2023, 7, 1), date(2024, 6, 30), Decimal("35"))
    assert (
        margin.current.start,
        margin.current.end,
        margin.current.value,
    ) == (date(2024, 7, 1), date(2025, 6, 30), Decimal("40"))

    assert len(report.source_cells) == 8
    for accession, year in ((_OLD, 2024), (_NEW, 2025)):
        expected_url = _SEC["_url"](accession, f"demo-{year}.htm")
        source_cells = {
            cell.source_coordinate: cell
            for cell in report.source_cells
            if cell.accession == accession
        }
        assert set(source_cells) == {"#fy-sales", "#fy-gross", "#inventory", "#receivables"}
        for anchor, cell in source_cells.items():
            assert cell.raw_content_hash == sha256(raw[accession]).hexdigest()
            assert cell.source_url == expected_url + anchor
            assert f'id="{anchor[1:]}"'.encode() in raw[accession]
            assert cell.unit == "USD"
    assert compare_archived_filings(tmp_path, _OLD, _NEW, as_of=_CUTOFF) == report


def test_original_annual_missing_full_year_never_substitutes_q4_or_ytd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _capture_annual(tmp_path, monkeypatch, include_current_full_year=False)
    compared = compare_archived_filings(tmp_path, _OLD, _NEW, as_of=_CUTOFF)
    margin = compared.changes[0]
    assert margin.status == "abstained" and margin.reason and margin.delta is None
    assert [change.delta for change in compared.changes[1:]] == [Decimal("20000"), Decimal("2.74")]
    assert not any(
        cell.accession == _NEW
        and cell.source_coordinate in {"#sales", "#gross", "#ytd-sales", "#ytd-gross"}
        for cell in compared.source_cells
    )


def test_annual_and_quarterly_records_cannot_be_compared_even_with_matching_end_dates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _capture_annual(tmp_path, monkeypatch)
    _FIXTURE["_capture"](tmp_path, _QUARTER, 2024)
    mixed = compare_archived_filings(tmp_path, _QUARTER, _NEW, as_of=_CUTOFF)
    assert all(
        change.status == "abstained" and change.reason and change.delta is None
        for change in mixed.changes
    )


def test_existing_quarterly_comparison_values_and_source_coordinates_are_preserved(
    tmp_path: Path,
) -> None:
    _FIXTURE["_capture"](tmp_path, _OLD, 2024)
    _FIXTURE["_capture"](tmp_path, _NEW, 2025)
    quarterly = compare_archived_filings(tmp_path, _OLD, _NEW, as_of=_CUTOFF)
    assert [change.delta for change in quarterly.changes] == [
        Decimal("-3"),
        Decimal("20000"),
        Decimal("2.74"),
    ]
    assert len(quarterly.source_cells) == 8
    assert {cell.source_coordinate for cell in quarterly.source_cells} == {
        "#sales",
        "#gross",
        "#inventory",
        "#receivables",
    }


def test_original_annual_legacy_tool_receipt_reopens_without_reprojecting_saved_packet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "archive"
    state = tmp_path / "state"
    _capture_annual(archive, monkeypatch)
    desk = run_path(str(_HERE / "test_terminal_desk_recovery.py"))
    desk["_configure"].__wrapped__(monkeypatch)
    calls = desk["_provider"](monkeypatch)
    command = desk["_COMMAND"] | {
        "as_of": _CUTOFF.isoformat(),
        "operation_id": "c30-original-annual-no-evidence",
    }
    issue_source_receipt = terminal_desk.filing_tool_receipt

    def legacy_project(_archive, _previous, _current, *, as_of, question, dataset_kind):
        # C30's public projection abstained before extracting any annual cell.
        return DeskPacket(question=question, as_of=as_of, dataset_kind=dataset_kind, evidence=())

    def legacy_source_receipt(root, request, packet):
        receipt = issue_source_receipt(root, request, packet)
        assert receipt is not None and not packet.evidence
        return receipt.model_copy(update={"schema_version": "aegis-filing-source-tool-v1"})

    async def scenario() -> None:
        # Recreate C30's original-backed operation in this local archive. Only
        # fixture production uses the old projector and tool-receipt schema.
        with monkeypatch.context() as fixture:
            fixture.setattr(terminal_desk, "filing_desk_packet", legacy_project)
            fixture.setattr(terminal_desk, "filing_tool_receipt", legacy_source_receipt)
            async with desk["_client"]((state, archive)) as old:
                submitted = await old.post(desk["_ROUTE"], json=command)
                assert submitted.status_code == 201, submitted.text
                issued = DeskReceipt.model_validate_json(submitted.content)
                assert issued.status == "abstained" and not issued.attempts
                url = f"{desk['_ROUTE']}/{issued.receipt_hash}"
                empty = await old.get(url + "/packet")
                assert (
                    empty.status_code == 200
                    and not DeskPacket.model_validate_json(empty.content).evidence
                )
        assert not calls

        async with desk["_client"]((state, archive)) as upgraded:
            reopened = await upgraded.get(url)
            assert reopened.status_code == 200 and reopened.content == submitted.content
            retried = await upgraded.post(desk["_ROUTE"], json=command)
            assert retried.status_code == 201 and retried.content == submitted.content
            frozen = await upgraded.get(url + "/packet")
            assert frozen.status_code == 200 and frozen.content == empty.content
            assert not calls

            fresh = await upgraded.post(
                desk["_ROUTE"], json=command | {"operation_id": "c31-original-annual"}
            )
            assert fresh.status_code == 201, fresh.text
            receipt = DeskReceipt.model_validate_json(fresh.content)
            assert receipt.status == "reviewed"
            computed = await upgraded.get(f"{desk['_ROUTE']}/{receipt.receipt_hash}/packet")
            assert computed.status_code == 200
            assert DeskPacket.model_validate_json(computed.content).evidence
        assert calls == [desk["_ANALYST"], desk["_REVIEWER"]]

    asyncio.run(scenario())
