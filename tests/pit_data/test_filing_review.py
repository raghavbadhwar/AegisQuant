from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from aegis.pit_data.archive import PITArchiveError, append_artifacts
from aegis.pit_data.filing_review import compare_archived_filings
from aegis.pit_data.models import PITArtifact
from aegis.pit_data.sec import SecFiling, SecPITClient
from aegis.sources.raw_store import RawStore

OLD = "0000000001-24-000001"
NEW = "0000000001-25-000001"
AFTER = datetime(2025, 8, 2, tzinfo=UTC)


def _fixture_markup(year: int, *, omit_profit: bool, trade_label: str) -> bytes:
    sales = 1000 if year == 2024 else 2000
    profit = 320 if year == 2024 else 580
    inventory = 440 if year == 2024 else 460
    receivables = "102.03" if year == 2024 else "104.77"
    profit_row = (
        f'<tr><td>Gross profit</td><td><ix:nonFraction id="gross" name="us-gaap:GrossProfit" '
        f'unitRef="usd" contextRef="quarter" scale="3">{profit}</ix:nonFraction></td></tr>'
    )
    return f"""<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
 xmlns:dei="http://xbrl.sec.gov/dei/2025" xmlns:us-gaap="http://fasb.org/us-gaap/2025"
 xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12"
 xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:iso4217="http://www.xbrl.org/2003/iso4217">
<body>
<ix:header>
<ix:hidden>
  <ix:nonNumeric name="dei:DocumentFiscalYearFocus" contextRef="quarter">{year}</ix:nonNumeric>
  <ix:nonNumeric name="dei:DocumentFiscalPeriodFocus" contextRef="quarter">Q2</ix:nonNumeric>
</ix:hidden>
<ix:resources>
  <xbrli:context id="quarter">
    <xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier>
    </xbrli:entity><xbrli:period><xbrli:startDate>{year}-04-01</xbrli:startDate>
    <xbrli:endDate>{year}-06-30</xbrli:endDate></xbrli:period>
  </xbrli:context>
  <xbrli:context id="ytd">
    <xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier>
    </xbrli:entity><xbrli:period><xbrli:startDate>{year}-01-01</xbrli:startDate>
    <xbrli:endDate>{year}-06-30</xbrli:endDate></xbrli:period>
  </xbrli:context>
  <xbrli:context id="instant">
    <xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier>
    </xbrli:entity><xbrli:period><xbrli:instant>{year}-06-30</xbrli:instant></xbrli:period>
  </xbrli:context>
  <xbrli:context id="segment">
    <xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier>
    <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:ProductOrServiceAxis">
      us-gaap:ProductMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
    <xbrli:period><xbrli:instant>{year}-06-30</xbrli:instant></xbrli:period>
  </xbrli:context>
  <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
</ix:resources>
</ix:header>
<table>
<tr><td>Net sales</td><td><ix:nonFraction id="sales" name="us-gaap:Revenues"
  unitRef="usd" contextRef="quarter" format="ixt:num-dot-decimal" scale="3">
  {sales:,}</ix:nonFraction></td></tr>
{"" if omit_profit else profit_row}
<tr><td>Total net sales</td><td><ix:nonFraction id="ytd-sales" name="us-gaap:Revenues"
  unitRef="usd" contextRef="ytd" scale="3">3000</ix:nonFraction></td></tr>
<tr><td>Inventory</td><td><ix:nonFraction id="inventory" name="us-gaap:InventoryNet"
  unitRef="usd" contextRef="instant" scale="3">{inventory}</ix:nonFraction></td></tr>
<tr><td>Inventory segment</td><td><ix:nonFraction id="segment-inventory" name="us-gaap:InventoryNet"
  unitRef="usd" contextRef="segment" scale="3">123</ix:nonFraction></td></tr>
<tr><td>{trade_label}</td><td><ix:nonFraction id="receivables"
  name="us-gaap:AccountsReceivableNetCurrent"
  unitRef="usd" contextRef="instant">{receivables}</ix:nonFraction></td></tr>
</table>
</body></html>""".encode()


def _capture(
    root: Path,
    accession: str,
    year: int,
    *,
    omit_profit: bool = False,
    trade_label: str = "Trade receivables, net",
) -> PITArtifact:
    filing = SecFiling(
        cik="0000000001",
        ticker="DEMO",
        form="10-Q",
        accession_number=accession,
        primary_document=f"demo-{year}.htm",
        period_end=datetime(year, 6, 30, tzinfo=UTC),
        filed_at=datetime(year, 8, 1, tzinfo=UTC),
        accepted_at=datetime(year, 8, 1, 12, tzinfo=UTC),
        available_at=datetime(year, 8, 2, tzinfo=UTC),
    )
    body = _fixture_markup(year, omit_profit=omit_profit, trade_label=trade_label)
    client = SecPITClient(
        "AegisQuant demo@example.com", RawStore(root / "raw"), fetch=lambda *_: body
    )
    receipt = client.filing_document(filing)
    artifact = PITArtifact(
        artifact_id=f"sec:{filing.cik}:{accession}",
        source="SEC_EDGAR",
        source_record_id=accession,
        entity_id="DEMO",
        security_id=f"sec:{filing.cik}",
        artifact_type="filing",
        form=filing.form,
        accession=accession,
        period_end=filing.period_end,
        filed_at=filing.filed_at,
        accepted_at=filing.accepted_at,
        available_at=filing.available_at,
        ingested_at=receipt.fetched_at,
        raw_path=receipt.raw_uri,
        sha256=receipt.content_hash,
        parser_version="sec-pit-v1",
        metadata={"cik": filing.cik, "primary_document": filing.primary_document},
    )
    append_artifacts(root / "normalized" / "artifact_ledger.jsonl", (artifact,))
    return artifact


def test_offline_filing_comparison_cites_visible_source_cells_and_enforces_cutoff(
    tmp_path: Path,
) -> None:
    prior = _capture(tmp_path, OLD, 2024)
    latest = _capture(tmp_path, NEW, 2025)
    before = compare_archived_filings(tmp_path, OLD, NEW, as_of=datetime(2025, 8, 1, tzinfo=UTC))
    assert {item.reason for item in before.changes} == {"input_after_cutoff"}
    assert before.source_cells == ()

    comparison = compare_archived_filings(tmp_path, OLD, NEW, as_of=AFTER)
    assert [change.delta for change in comparison.changes] == [
        Decimal("-3"),
        Decimal("20000"),
        Decimal("2.74"),
    ]
    assert len(comparison.source_cells) == 8
    assert len(comparison.observations) == 6
    for cell in comparison.source_cells:
        artifact = prior if cell.accession == OLD else latest
        assert artifact.sha256 == cell.raw_content_hash
        assert cell.source_url.startswith("https://www.sec.gov/Archives/edgar/data/1/")
        assert cell.source_url.endswith(cell.source_coordinate)
        assert f'id="{cell.source_coordinate[1:]}"' in Path(artifact.raw_path).read_text()
    assert compare_archived_filings(tmp_path, OLD, NEW, as_of=AFTER) == comparison

    Path(latest.raw_path).write_text("corrupted")
    with pytest.raises(PITArchiveError, match="hash mismatch"):
        compare_archived_filings(tmp_path, OLD, NEW, as_of=AFTER)


def test_missing_operands_withhold_only_the_affected_changes(tmp_path: Path) -> None:
    _capture(tmp_path, OLD, 2024)
    _capture(
        tmp_path,
        NEW,
        2025,
        omit_profit=True,
        trade_label="Trade and other receivables, net",
    )
    comparison = compare_archived_filings(tmp_path, OLD, NEW, as_of=AFTER)
    assert [item.status for item in comparison.changes] == ["abstained", "compared", "abstained"]
    assert [(item.metric, item.side) for item in comparison.observations] == [
        ("gross_margin_pct", "previous"),
        ("inventory_balance", "previous"),
        ("inventory_balance", "current"),
        ("net_trade_receivables", "previous"),
    ]
    assert len(comparison.source_cells) == 5


def test_filing_catalog_lists_eligible_accessions_without_exposing_raw_paths(
    tmp_path: Path,
) -> None:
    from aegis.pit_data.filing_catalog import list_archived_filings

    _capture(tmp_path, OLD, 2024)
    _capture(tmp_path, NEW, 2025)
    before = list_archived_filings(tmp_path, as_of=datetime(2025, 8, 1, tzinfo=UTC), cik="1")
    assert [row.accession for row in before] == [OLD]
    assert before[0].cik == "0000000001"
    assert before[0].form == "10-Q"
    assert before[0].filed_at == datetime(2024, 8, 1, tzinfo=UTC)
    assert "raw_path" not in before[0].model_dump()
    assert [row.accession for row in list_archived_filings(tmp_path, as_of=AFTER)] == [NEW, OLD]
    assert list_archived_filings(tmp_path, as_of=AFTER, cik="2") == ()
