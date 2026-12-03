from pathlib import Path

import pytest

from aegis.pit_data.builder import bootstrap


def test_bootstrap_creates_only_empty_local_lake_structure(tmp_path: Path) -> None:
    root = bootstrap(tmp_path / "pit")
    assert (root / "raw" / "sec").is_dir()
    assert (root / "normalized").is_dir()
    assert (root / "snapshots").is_dir()
    assert "Synthetic data is prohibited" in (root / "README.md").read_text()


def test_ingestion_rejects_inverted_date_window(tmp_path: Path) -> None:
    from datetime import date

    from aegis.pit_data.builder import PITBuildError, ingest_sec

    with pytest.raises(PITBuildError, match="end"):
        ingest_sec(
            tmp_path,
            "AegisQuant test@example.com",
            ("AAPL",),
            filing_start=date(2022, 1, 1),
            filing_end=date(2021, 1, 1),
        )


def test_ingest_captures_original_and_amendment_with_one_ledger_row_each(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from aegis.pit_data.archive import read_artifact_ledger
    from aegis.pit_data.builder import ingest_sec
    from aegis.pit_data.sec import SecPITClient

    archive = {
        "aapl-original.htm": b"<html>Original bytes</html>\n",
        "aapl-amendment.htm": b"<html>Amended bytes</html>\n",
    }
    submission_rows = {
        "accessionNumber": ["0000320193-25-000001", "0000320193-25-000002"],
        "filingDate": ["2025-05-01", "2025-06-01"],
        "acceptanceDateTime": ["2025-05-02T01:00:00Z", "2025-06-01T17:00:00Z"],
        "reportDate": ["2025-03-31", "2025-03-31"],
        "form": ["10-Q", "10-Q/A"],
        "primaryDocument": list(archive),
    }
    submission_count = 1

    def fetch(_client: SecPITClient, url: str, _media_type: str) -> bytes:
        if url.endswith("/company_tickers.json"):
            payload: object = {"0": {"ticker": "AAPL", "cik_str": 320193}}
        elif "/submissions/" in url:
            payload = {
                "tickers": ["AAPL"],
                "filings": {
                    "recent": {
                        field: values[:submission_count]
                        for field, values in submission_rows.items()
                    }
                },
            }
        elif "/companyfacts/" in url:
            payload = {
                "facts": {
                    "us-gaap": {
                        "Revenues": {
                            "units": {
                                "USD": [
                                    {
                                        "val": 10,
                                        "form": "10-Q",
                                        "accn": "0000320193-25-000001",
                                        "filed": "2025-05-01",
                                        "end": "2025-03-31",
                                    }
                                ]
                            }
                        }
                    }
                }
            }
        else:
            return archive[url.rsplit("/", 1)[-1]]
        return json.dumps(payload).encode()

    monkeypatch.setattr(SecPITClient, "_http_fetch", fetch)
    first = ingest_sec(tmp_path, "AegisQuant test@example.com", ("AAPL",))
    assert ingest_sec(tmp_path, "AegisQuant test@example.com", ("AAPL",)) == first

    submission_count = 2
    captured = ingest_sec(tmp_path, "AegisQuant test@example.com", ("AAPL",))
    assert captured == read_artifact_ledger(tmp_path / "normalized" / "artifact_ledger.jsonl")
    assert captured[0] == first[0]
    assert [item.form for item in captured] == ["10-Q", "10-Q/A"]
    assert captured[0].accepted_at is not None
    assert [Path(item.raw_path).read_bytes() for item in captured] == list(archive.values())
    from aegis.pit_data.fundamentals import PITFundamentalFact

    versions = (tmp_path / "normalized" / "fundamental_fact_versions.jsonl").read_text()
    assert PITFundamentalFact.model_validate_json(versions).available_at == captured[0].available_at
