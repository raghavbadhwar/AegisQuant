"""Exercise the opt-in EDGAR capture and offline reader through public entry points."""

from __future__ import annotations

import json
import runpy
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from aegis.contracts import RawDocumentReceipt
from aegis.pit_data.archive import PITArchiveError, read_artifact_ledger
from aegis.pit_data.filing_review import compare_archived_filings
from aegis.pit_data.sec import SecPITClient
from apps.cli import app

_OLD = "0000000001-24-000001"
_NEW = "0000000001-25-000001"
_CUTOFF = datetime(2025, 8, 3, tzinfo=UTC)
_ACCEPTED = datetime(2025, 8, 1, 22, 3, 34, tzinfo=UTC)
_SEC = "https://www.sec.gov"
_LEDGER = "normalized/artifact_ledger.jsonl"


def _url(accession: str, filename: str) -> str:
    return f"{_SEC}/Archives/edgar/data/1/{accession.replace('-', '')}/{filename}"


def _submission_url(accession: str) -> str:
    return _url(accession, f"{accession}.txt")


def _exhibit() -> bytes:
    return (
        b"<DOCUMENT>\n<TYPE>EX-31.1\n<SEQUENCE>2\n<FILENAME>exhibit.htm\n"
        b"<DESCRIPTION>Exhibit\n<TEXT>\n<html>Other document</html>\n</TEXT>\n</DOCUMENT>\n"
    )


def _document(year: int, primary: bytes) -> bytes:
    return (
        (
            f"<DOCUMENT>\n<TYPE>10-Q\n<SEQUENCE>1\n<FILENAME>demo-{year}.htm\n"
            "<DESCRIPTION>10-Q\n<TEXT>\n<XBRL>\n"
        ).encode()
        + primary
        + b"</XBRL>\n</TEXT>\n</DOCUMENT>\n"
    )


def _submission(accession: str, year: int, primary: bytes) -> bytes:
    header = f"""<SEC-DOCUMENT>{accession}.txt : {year}0802
<SEC-HEADER>{accession}.hdr.sgml : {year}0802
<ACCEPTANCE-DATETIME>{year}0801180334
ACCESSION NUMBER:		{accession}
CONFORMED SUBMISSION TYPE:	10-Q
PUBLIC DOCUMENT COUNT:		2
CONFORMED PERIOD OF REPORT:	{year}0630
FILED AS OF DATE:		{year}0802

FILER:

	COMPANY DATA:
		COMPANY CONFORMED NAME:			DEMO
		CENTRAL INDEX KEY:			0000000001

	FILING VALUES:
		FORM TYPE:		10-Q
</SEC-HEADER>
"""
    return header.encode() + _document(year, primary) + _exhibit() + b"</SEC-DOCUMENT>\n"


class _Source:
    def __init__(self, markup: Callable[..., bytes]) -> None:
        self.urls: list[str] = []
        self.primaries = {
            accession: b"\r\n"
            + markup(year, omit_profit=False, trade_label="Trade receivables, net").replace(
                b"\n", b"\r\n"
            )
            + b"\r\n \n"
            for accession, year in ((_OLD, 2024), (_NEW, 2025))
        }
        self.bodies = {
            _submission_url(accession): _submission(accession, year, self.primaries[accession])
            for accession, year in ((_OLD, 2024), (_NEW, 2025))
        }
        self.bodies.update(
            {
                _url(_OLD, "demo-2024.htm"): self.primaries[_OLD],
                _url(_NEW, "demo-2025.htm"): self.primaries[_NEW],
                f"{_SEC}/files/company_tickers.json": b'{"0":{"ticker":"DEMO","cik_str":1}}',
                "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json": b'{"facts":{}}',
                "https://data.sec.gov/submissions/CIK0000000001.json": json.dumps(
                    {
                        "tickers": ["DEMO"],
                        "filings": {
                            "recent": {
                                "accessionNumber": [_NEW, _OLD],
                                "acceptanceDateTime": [
                                    "2025-08-01T22:03:34Z",
                                    "2024-08-01T22:03:34Z",
                                ],
                                "filingDate": ["2025-08-02", "2024-08-02"],
                                "form": ["10-Q", "10-Q"],
                                "primaryDocument": ["demo-2025.htm", "demo-2024.htm"],
                                "reportDate": ["2025-06-30", "2024-06-30"],
                            }
                        },
                    }
                ).encode(),
            }
        )

    def fetch(self, url: str, _media_type: str) -> bytes:
        self.urls.append(url)
        return self.bodies[url]


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> _Source:
    fixture = runpy.run_path(str(Path(__file__).parents[1] / "pit_data/test_filing_review.py"))
    sec = _Source(fixture["_fixture_markup"])

    def fetch(_client: SecPITClient, url: str, media_type: str) -> bytes:
        return sec.fetch(url, media_type)

    monkeypatch.setattr(SecPITClient, "_http_fetch", fetch)
    return sec


def _ingest(root: Path, *, original: bool) -> Result:
    arguments = [
        "pit",
        "ingest-sec",
        "DEMO",
        "--sec-user-agent",
        "AegisQuant test@example.com",
        "--root",
        str(root),
    ]
    if original:
        arguments.append("--original-primary")
    return CliRunner().invoke(app, arguments)


def _ok(result: Result) -> None:
    assert result.exit_code == 0, f"{result.output}\n{result.exception!r}"
    assert json.loads(result.output)["artifact_count"] == 2


def _source_receipt(root: Path, url: str, body: bytes) -> tuple[Path, Path]:
    digest = sha256(body).hexdigest()
    matches = []
    for path in (root / "raw" / digest[:2]).glob(f"{digest}.*.json"):
        receipt = RawDocumentReceipt.model_validate_json(path.read_bytes())
        if receipt.url == url:
            matches.append((path, receipt))
    assert matches
    path, captured = matches[0]
    assert captured.status_code == 200
    assert captured.content_hash == digest
    assert captured.byte_length == len(body)
    raw = path.with_name(Path(captured.raw_uri).name)
    assert raw.read_bytes() == body
    return path, raw


def _compare(root: Path):
    return compare_archived_filings(root, _OLD, _NEW, as_of=_CUTOFF)


def test_original_capture_preserves_exact_source_bytes_at_cutoff_and_after_relocation(
    tmp_path: Path, source: _Source
) -> None:
    root = tmp_path / "original"
    _ok(_ingest(root, original=True))
    assert source.urls.count(_submission_url(_OLD)) == 1
    assert source.urls.count(_submission_url(_NEW)) == 1
    assert _url(_NEW, "demo-2025.htm") not in source.urls
    for accession in (_OLD, _NEW):
        url = _submission_url(accession)
        _source_receipt(root, url, source.bodies[url])

    filings = {item.accession: item for item in read_artifact_ledger(root / _LEDGER)}
    assert filings[_NEW].accepted_at == _ACCEPTED
    assert filings[_NEW].filed_at == datetime(2025, 8, 2, tzinfo=UTC)
    assert filings[_NEW].available_at == _CUTOFF
    for accession, filing in filings.items():
        assert filing.sha256 == sha256(source.primaries[accession]).hexdigest()
        assert Path(filing.raw_path).read_bytes() == source.primaries[accession]

    before_cutoff = compare_archived_filings(
        root, _OLD, _NEW, as_of=_CUTOFF - timedelta(microseconds=1)
    )
    assert not before_cutoff.source_cells
    assert {change.reason for change in before_cutoff.changes} == {"input_after_cutoff"}
    compared = _compare(root)
    assert [change.delta for change in compared.changes] == [
        Decimal("-3"),
        Decimal("20000"),
        Decimal("2.74"),
    ]
    assert len(compared.source_cells) == 8
    for cell in compared.source_cells:
        filing = filings[cell.accession]
        document = "demo-2024.htm" if cell.accession == _OLD else "demo-2025.htm"
        assert cell.raw_content_hash == filing.sha256
        assert cell.source_url == _url(cell.accession, document) + cell.source_coordinate

    old_source_urls = list(source.urls)
    moved = root.rename(tmp_path / "relocated")
    assert _compare(moved) == compared
    assert source.urls == old_source_urls


@pytest.mark.parametrize("mutated", ["accession", "form", "filename", "acceptance", "duplicate"])
def test_mismatched_or_ambiguous_submission_never_publishes_a_filing(
    tmp_path: Path, source: _Source, mutated: str
) -> None:
    url = _submission_url(_NEW)
    body = source.bodies[url]
    if mutated == "duplicate":
        body = body.replace(
            b"<DOCUMENT>\n<TYPE>EX-31.1",
            _document(2025, source.primaries[_NEW]) + b"<DOCUMENT>\n<TYPE>EX-31.1",
            1,
        )
        body = body.replace(b"DOCUMENT COUNT:\t\t2", b"DOCUMENT COUNT:\t\t3", 1)
    else:
        old, new = {
            "accession": (
                b"ACCESSION NUMBER:\t\t0000000001-25-000001",
                b"ACCESSION NUMBER:\t\t0000000001-25-000002",
            ),
            "form": (b"CONFORMED SUBMISSION TYPE:\t10-Q", b"CONFORMED SUBMISSION TYPE:\t10-K"),
            "filename": (b"<FILENAME>demo-2025.htm", b"<FILENAME>unmatched.htm"),
            "acceptance": (
                b"<ACCEPTANCE-DATETIME>20250801180334",
                b"<ACCEPTANCE-DATETIME>20250801180335",
            ),
        }[mutated]
        assert old in body
        body = body.replace(old, new, 1)
    source.bodies[url] = body

    result = _ingest(tmp_path, original=True)
    assert result.exit_code != 0, result.output
    assert url in source.urls
    assert _NEW not in {item.accession for item in read_artifact_ledger(tmp_path / _LEDGER)}


@pytest.mark.parametrize("defect", ["missing receipt", "missing body", "corrupted body"])
def test_offline_read_requires_the_complete_submission_and_its_receipt(
    tmp_path: Path, source: _Source, defect: str
) -> None:
    _ok(_ingest(tmp_path, original=True))
    assert len(_compare(tmp_path).source_cells) == 8
    url = _submission_url(_NEW)
    receipt_path, body_path = _source_receipt(tmp_path, url, source.bodies[url])
    if defect == "corrupted body":
        payload = body_path.read_bytes()
        body_path.write_bytes(payload.replace(b"Other document", b"Other Document", 1))
    else:
        (receipt_path if defect == "missing receipt" else body_path).unlink()

    _assert_no_verified_comparison(tmp_path)


def _assert_no_verified_comparison(root: Path) -> None:
    try:
        invalid = _compare(root)
    except PITArchiveError:
        return
    assert not invalid.source_cells
    assert all(change.delta is None for change in invalid.changes)


@pytest.mark.parametrize("missing", ["body", "source receipt", "derivation receipt"])
def test_retry_retains_original_provenance_and_cannot_replace_missing_first_evidence(
    tmp_path: Path, source: _Source, missing: str
) -> None:
    _ok(_ingest(tmp_path, original=True))
    ledger = tmp_path / _LEDGER
    first_ledger = ledger.read_bytes()
    comparison = _compare(tmp_path)
    assert len(comparison.source_cells) == 8
    url = _submission_url(_NEW)
    receipt_path, body_path = _source_receipt(tmp_path, url, source.bodies[url])
    primary_digest = sha256(source.primaries[_NEW]).hexdigest()
    derivations = tuple(
        (tmp_path / "raw" / primary_digest[:2]).glob(
            f"{primary_digest}.filing-original-{_NEW}.*.json"
        )
    )
    assert len(derivations) == 1

    _ok(_ingest(tmp_path, original=True))
    assert ledger.read_bytes() == first_ledger
    assert _compare(tmp_path) == comparison

    paths = {
        "body": body_path,
        "source receipt": receipt_path,
        "derivation receipt": derivations[0],
    }
    paths[missing].unlink()
    _assert_no_verified_comparison(tmp_path)
    assert ledger.read_bytes() == first_ledger


def test_legacy_ingest_stays_readable_and_same_accession_cannot_change_capture_mode(
    tmp_path: Path, source: _Source
) -> None:
    _ok(_ingest(tmp_path, original=False))
    assert _url(_NEW, "demo-2025.htm") in source.urls
    assert _submission_url(_NEW) not in source.urls
    ledger = tmp_path / _LEDGER
    old_ledger = ledger.read_bytes()
    old_comparison = _compare(tmp_path)
    assert len(old_comparison.source_cells) == 8

    conflict = _ingest(tmp_path, original=True)
    assert conflict.exit_code != 0, conflict.output
    assert ledger.read_bytes() == old_ledger
    assert _compare(tmp_path) == old_comparison
