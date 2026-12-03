from decimal import Decimal
from pathlib import Path

import pytest
from test_filing_review import AFTER, NEW, OLD, _capture

from aegis.harness.desk_evidence import filing_desk_packet
from aegis.pit_data.filing_review import compare_archived_filings

_TRADE = "net_trade_receivables"


@pytest.mark.parametrize(
    ("caption", "trade_only"),
    [
        pytest.param("Trade and finance receivables, net", False, id="finance"),
        pytest.param("TRADE\tAND \n FINANCING RECEIVABLES, NET", False, id="case-and-spacing"),
        pytest.param("Trade &amp; financing receivables, net", False, id="ampersand"),
        pytest.param("Financing and trade receivables, net", False, id="finance-first"),
        pytest.param("Trade and other receivables, net", False, id="trade-and-other"),
        pytest.param("Trade receivables, net", True, id="trade-only"),
        pytest.param(
            "Trade receivables, net (excluding financing receivables)", True, id="exclusion"
        ),
    ],
)
def test_receivables_caption_controls_only_current_trade_evidence(
    tmp_path: Path, caption: str, trade_only: bool
) -> None:
    old = _capture(tmp_path, OLD, 2024)
    current = _capture(tmp_path, NEW, 2025, trade_label=caption)
    comparison = compare_archived_filings(tmp_path, OLD, NEW, as_of=AFTER)
    changes = {change.metric: change for change in comparison.changes}
    assert changes["gross_margin_pct"].delta == Decimal("-3")
    assert changes["inventory_balance"].delta == Decimal("20000")
    trade = changes[_TRADE]
    if trade_only:
        assert (trade.status, trade.delta) == ("compared", Decimal("2.74"))
    else:
        assert (trade.status, trade.reason, trade.delta) == ("abstained", "missing_input", None)

    observations = {
        (row.metric, row.side): row.observation.value for row in comparison.observations
    }
    expected = {
        ("gross_margin_pct", "previous"): Decimal("32"),
        ("gross_margin_pct", "current"): Decimal("29"),
        ("inventory_balance", "previous"): Decimal("440000"),
        ("inventory_balance", "current"): Decimal("460000"),
        (_TRADE, "previous"): Decimal("102.03"),
    }
    if trade_only:
        expected[(_TRADE, "current")] = Decimal("104.77")
    assert observations == expected

    anchors = {
        (accession, anchor)
        for accession in (OLD, NEW)
        for anchor in ("#gross", "#sales", "#inventory")
    }
    anchors.add((OLD, "#receivables"))
    if trade_only:
        anchors.add((NEW, "#receivables"))
    assert {(cell.accession, cell.source_coordinate) for cell in comparison.source_cells} == anchors
    for cell in comparison.source_cells:
        capture = old if cell.accession == OLD else current
        assert cell.raw_content_hash == capture.sha256
        assert cell.source_url.endswith(
            str(capture.metadata["primary_document"]) + cell.source_coordinate
        )

    packet = filing_desk_packet(
        tmp_path,
        OLD,
        NEW,
        as_of=AFTER,
        question="How did net trade receivables change?",
        dataset_kind="synthetic",
    )
    raw_ids = {
        row.source_id
        for row in packet.evidence
        if not row.source_id.startswith("filing-comparison:")
    }
    assert raw_ids == {cell.fact_id for cell in comparison.source_cells}
    derived = [
        row.text.casefold()
        for row in packet.evidence
        if row.source_id.startswith("filing-comparison:")
    ]
    assert len(derived) == (3 if trade_only else 2)
    assert any("net trade receivables" in text for text in derived) is trade_only
