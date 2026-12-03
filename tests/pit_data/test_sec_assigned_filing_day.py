from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_filing_review import NEW, OLD, _fixture_markup

from aegis.contracts import FilingFact
from aegis.harness.desk_evidence import filing_desk_packet
from aegis.pit_data.builder import ingest_sec
from aegis.pit_data.filing_review import compare_archived_filings
from aegis.pit_data.models import PITArtifact
from aegis.pit_data.sec import SecPITClient

# Thursday at 18:17 Eastern is outside the same-day SEC filing window.
_ACCEPTED = datetime(2025, 7, 31, 22, 17, 43, tzinfo=UTC)
_FILED = datetime(2025, 8, 1, tzinfo=UTC)
_AVAILABLE = datetime(2025, 8, 2, tzinfo=UTC)
_QUESTION = "What changed in inventory and gross margin?"


def _ingest_pair(
    lake: Path, monkeypatch: pytest.MonkeyPatch, *, acceptance: datetime | None
) -> tuple[PITArtifact, PITArtifact]:
    documents = {
        f"demo-{year}.htm": _fixture_markup(
            year, omit_profit=False, trade_label="Trade receivables, net"
        )
        for year in (2024, 2025)
    }

    def fetch(_client: SecPITClient, url: str, _media_type: str) -> bytes:
        if url.endswith("/company_tickers.json"):
            payload: object = {"0": {"ticker": "DEMO", "cik_str": 1}}
        elif url.endswith("/submissions/CIK0000000001.json"):
            payload = {
                "tickers": ["DEMO"],
                "filings": {
                    "recent": {
                        "accessionNumber": [OLD, NEW],
                        "filingDate": ["2024-08-01", _FILED.date().isoformat()],
                        "acceptanceDateTime": [
                            "2024-08-01T12:00:00Z",
                            acceptance.isoformat() if acceptance else "",
                        ],
                        "reportDate": ["2024-06-30", "2025-06-30"],
                        "form": ["10-Q", "10-Q"],
                        "primaryDocument": list(documents),
                    }
                },
            }
        elif url.endswith("/companyfacts/CIK0000000001.json"):
            payload = {"facts": {}}
        else:
            return documents[url.rsplit("/", 1)[-1]]
        return json.dumps(payload).encode()

    monkeypatch.setattr(SecPITClient, "_http_fetch", fetch)
    previous, current = ingest_sec(lake, "AegisQuant test@example.com", ("DEMO",))
    return previous, current


def test_after_cutoff_acceptance_preserves_assigned_day_and_releases_evidence_at_availability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prior, current = _ingest_pair(tmp_path, monkeypatch, acceptance=_ACCEPTED)
    assert prior.filed_at < prior.accepted_at < prior.available_at
    assert current.accession == NEW
    assert current.accepted_at == _ACCEPTED < current.filed_at == _FILED
    assert current.available_at == _AVAILABLE

    before = _AVAILABLE - timedelta(microseconds=1)
    early = compare_archived_filings(tmp_path, OLD, NEW, as_of=before)
    assert {change.reason for change in early.changes} == {"input_after_cutoff"}
    assert early.source_cells == early.observations == ()
    early_packet = filing_desk_packet(
        tmp_path, OLD, NEW, as_of=before, question=_QUESTION, dataset_kind="synthetic"
    )
    assert early_packet.evidence == ()

    comparison = compare_archived_filings(tmp_path, OLD, NEW, as_of=_AVAILABLE)
    assert [(change.metric, change.status, change.delta) for change in comparison.changes] == [
        ("gross_margin_pct", "compared", Decimal("-3")),
        ("inventory_balance", "compared", Decimal("20000")),
        ("net_trade_receivables", "compared", Decimal("2.74")),
    ]
    assert {cell.accession for cell in comparison.source_cells} == {OLD, NEW}
    new_ids = {cell.fact_id for cell in comparison.source_cells if cell.accession == NEW}
    assert len(new_ids) == 4
    assert all(
        cell.raw_content_hash == current.sha256 and cell.source_url.endswith(cell.source_coordinate)
        for cell in comparison.source_cells
        if cell.accession == NEW
    )
    packet = filing_desk_packet(
        tmp_path, OLD, NEW, as_of=_AVAILABLE, question=_QUESTION, dataset_kind="synthetic"
    )
    assert packet.as_of == _AVAILABLE
    assert packet.eligible() == packet.evidence
    new_evidence = [item for item in packet.evidence if item.source_id in new_ids]
    assert {item.source_id for item in new_evidence} == new_ids
    assert all(
        item.available_at == _AVAILABLE and current.sha256 in item.text and NEW in item.text
        for item in new_evidence
    )


def test_date_only_capture_remains_unsupported_for_verified_filing_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, current = _ingest_pair(tmp_path, monkeypatch, acceptance=None)
    assert current.filed_at == _FILED and current.accepted_at is None
    assert current.available_at == _AVAILABLE
    review = compare_archived_filings(tmp_path, OLD, NEW, as_of=_AVAILABLE)
    assert {change.reason for change in review.changes} == {"verified_acceptance_time_unavailable"}
    assert review.source_cells == review.observations == ()
    assert not filing_desk_packet(
        tmp_path, OLD, NEW, as_of=_AVAILABLE, question=_QUESTION, dataset_kind="synthetic"
    ).evidence


def test_normalized_fact_retains_both_clocks_and_requires_availability_at_or_after_each() -> None:
    values = {
        "fact_id": "example-revenues",
        "ticker": "DEMO",
        "concept": "us-gaap:Revenues",
        "value": Decimal("2000000"),
        "unit": "USD",
        "period_start": date(2025, 4, 1),
        "period_end": date(2025, 6, 30),
        "fiscal_year": 2025,
        "fiscal_period": "Q2",
        "form": "10-Q",
        "accession_number": NEW,
        "filed_at": _FILED,
        "accepted_at": _ACCEPTED,
        "available_at": _AVAILABLE,
        "source_coordinate": "#sales",
        "raw_content_hash": "a" * 64,
        "revision": 0,
    }
    fact = FilingFact.model_validate(values)
    assert (fact.accepted_at, fact.filed_at, fact.available_at) == (_ACCEPTED, _FILED, _AVAILABLE)
    with pytest.raises(ValidationError):
        FilingFact.model_validate(values | {"available_at": _FILED - timedelta(microseconds=1)})
    with pytest.raises(ValidationError):
        FilingFact.model_validate(values | {"accepted_at": _AVAILABLE + timedelta(microseconds=1)})
