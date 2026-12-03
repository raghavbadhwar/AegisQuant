from __future__ import annotations

import json
import runpy
import sys
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest

from aegis.contracts import (
    FetchedDocument,
    RawDocumentReceipt,
    SourceManifest,
    SourceRequest,
    canonical_json,
)
from aegis.pit_data.archive import read_artifact_ledger
from aegis.sources.adapters import DirectHTTPConnector

_COMMIT = "4b38d1b60ed63dc937d62613dd442278690a2ca1"
_ROOT = f"https://raw.githubusercontent.com/US-CBO/cbo-data/{_COMMIT}/data/economic/economic_projections"
_PINS = {
    "2025-01": (
        "2025-01-17",
        "60870",
        "d62a6138d19d14d9fec117742683edb716f3810de302950d20592384b92523ea",
    ),
    "2025-09": (
        "2025-09-12",
        "61236",
        "31c2986c194dd83ea188399961dfc87c6c694adbde13e6a102c934bef439591c",
    ),
    "2026-02": (
        "2026-02-11",
        "61882",
        "eda9f9eb6607461621504a973ff7609ef627ccfd02d8096219843efccf55ca7f",
    ),
}
_AVAILABLE = datetime(2026, 5, 28, 4, tzinfo=UTC)
_FETCHED = datetime(2026, 7, 3, 18, tzinfo=UTC)
_QUARTER = "2026q3"
_LEDGER = "normalized/cbo_vintages.jsonl"


def _url(vintage: str) -> str:
    return f"{_ROOT}/quarterly_{vintage}.csv"


def _csv(number: int) -> bytes:
    return (
        "date,variable,value,estimate_type\n"
        "2026q3,real_gdp_pct_change,90,actual\n"
        f"2026q3,real_gdp_pct_change,{number}.1234567890123456789,projected\n"
        f"2026q3,unemployment_rate,4.{number}81,projected\n"
        f"2026q3,treasury_note_rate_10yr,3.{number}09,projected\n"
        "2026q3,treasury_bill_rate_3mo,2.1,projected\n"
        "2026q4,real_gdp_pct_change,99,projected\n"
    ).encode()


def _install_mock(
    monkeypatch: pytest.MonkeyPatch,
    *,
    duplicate_vintage: str | None = None,
    wrong_second_body: bool = False,
) -> tuple[dict[str, bytes], list[str]]:
    cbo = import_module("aegis.pit_data.cbo")
    pins = cbo._VINTAGES
    assert {
        pin.vintage: (str(pin.report_date), str(pin.report_id), pin.sha256) for pin in pins
    } == _PINS
    assert {pin.source_url for pin in pins} == {_url(vintage) for vintage in _PINS}
    bodies = {_url(vintage): _csv(i) for i, vintage in enumerate(_PINS, 1)}
    if duplicate_vintage is not None:
        bodies[_url(duplicate_vintage)] += b"2026q3,real_gdp_pct_change,22,projected\n"
    monkeypatch.setattr(
        cbo,
        "_VINTAGES",
        tuple(replace(pin, sha256=sha256(bodies[pin.source_url]).hexdigest()) for pin in pins),
    )
    downloaded: list[str] = []

    def fetch(
        connector: DirectHTTPConnector,
        request: SourceRequest,
        manifest: SourceManifest,
        request_id: str,
    ) -> FetchedDocument:
        url = connector.url_builder(request, manifest)
        assert request.mode == "live_research"
        assert set(manifest.domains) == {"raw.githubusercontent.com"}
        assert url in bodies
        downloaded.append(url)
        body = bodies[url] + (b"altered" if wrong_second_body and len(downloaded) == 2 else b"")
        return FetchedDocument(
            source_id=manifest.source_id,
            request_id=request_id,
            url=url,
            connector="direct-http",
            connector_version="direct-http-v1",
            status_code=200,
            headers={"content-type": "text/csv"},
            body=body,
            fetched_at=_FETCHED,
            media_type="text/csv",
        )

    monkeypatch.setattr(DirectHTTPConnector, "fetch", fetch)
    return bodies, downloaded


def _cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lake: Path,
    command: str,
    *args: str,
) -> tuple[int, str]:
    capsys.readouterr()
    argv = ["apps.cbo_vintages", command, "--lake", str(lake), *args]
    code = 0
    with monkeypatch.context() as parent:
        parent.setattr(sys, "argv", argv)
        try:
            runpy.run_module("apps.cbo_vintages", run_name="__main__")
        except SystemExit as exc:
            code = int(exc.code or 0)
    output = capsys.readouterr()
    return code, output.out


def _query(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lake: Path,
    *,
    as_of: str = "2026-05-28T04:00:00Z",
    quarter: str = _QUARTER,
) -> tuple[int, str]:
    return _cli(monkeypatch, capsys, lake, "query", "--as-of", as_of, "--quarter", quarter)


def _parse_ok(result: tuple[int, str]) -> list[dict[str, Any]]:
    code, output = result
    assert code == 0 and output
    rows = json.loads(output, parse_float=Decimal)
    assert isinstance(rows, list)
    return rows


def test_pinned_vintages_are_retry_stable_and_eligible_only_at_csv_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bodies, downloaded = _install_mock(monkeypatch)
    capture = _parse_ok(_cli(monkeypatch, capsys, tmp_path, "capture"))
    assert len(capture) == 3
    assert sorted(downloaded) == sorted(bodies)
    ledger = tmp_path / _LEDGER
    original = ledger.read_bytes()
    assert len(read_artifact_ledger(ledger)) == 3
    assert len(_parse_ok(_cli(monkeypatch, capsys, tmp_path, "capture"))) == 3
    assert ledger.read_bytes() == original
    by_hash = {artifact.sha256: artifact for artifact in read_artifact_ledger(ledger)}
    for url, body in bodies.items():
        capture_artifact = by_hash[sha256(body).hexdigest()]
        raw = tmp_path / capture_artifact.raw_path
        assert raw.read_bytes() == body
        assert capture_artifact.available_at == _AVAILABLE
        assert capture_artifact.ingested_at == _FETCHED
        receipts = [
            RawDocumentReceipt.model_validate_json(path.read_bytes())
            for path in raw.parent.glob(f"{capture_artifact.sha256}.*.json")
        ]
        assert any(
            receipt.url == url
            and receipt.content_hash == capture_artifact.sha256
            and receipt.fetched_at == _FETCHED
            and receipt.byte_length == len(body)
            for receipt in receipts
        )

    request_count = len(downloaded)
    assert (
        _parse_ok(_query(monkeypatch, capsys, tmp_path, as_of="2026-05-28T03:59:59.999999Z")) == []
    )
    rows = _parse_ok(_query(monkeypatch, capsys, tmp_path, as_of="2026-05-28T00:00:00-04:00"))
    assert len(rows) == 9
    assert len(downloaded) == request_count
    table = {(row["vintage"], row["series_id"]): row for row in rows}
    for i, (vintage, (report_date, report_id, _)) in enumerate(_PINS.items(), 1):
        for series, value, unit, line in (
            ("real_gdp_pct_change", f"{i}.1234567890123456789", "percent_annualized", 3),
            ("unemployment_rate", f"4.{i}81", "percent", 4),
            ("treasury_note_rate_10yr", f"3.{i}09", "percent", 5),
        ):
            row = table[vintage, series]
            assert Decimal(row["value"]) == Decimal(value)
            assert (row["quarter"], row["unit"], row["csv_line"]) == (_QUARTER, unit, line)
            assert row["report_date"] == report_date
            assert row["report_url"] == f"https://www.cbo.gov/publication/{report_id}"
            assert datetime.fromisoformat(row["available_at"]) == _AVAILABLE
            assert row["raw_sha256"] == sha256(bodies[_url(vintage)]).hexdigest()
            assert row["source_url"] == _url(vintage)


def test_wrong_hash_cannot_publish_the_pinned_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, downloaded = _install_mock(monkeypatch, wrong_second_body=True)
    assert _cli(monkeypatch, capsys, tmp_path, "capture")[0] != 0
    assert len(set(downloaded)) >= 2
    assert read_artifact_ledger(tmp_path / _LEDGER) == ()


def test_duplicate_projected_selected_row_never_produces_forecasts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_mock(monkeypatch, duplicate_vintage="2025-09")
    code, _ = _cli(monkeypatch, capsys, tmp_path, "capture")
    if code == 0:
        assert _query(monkeypatch, capsys, tmp_path)[0] != 0
    else:
        assert read_artifact_ledger(tmp_path / _LEDGER) == ()


@pytest.mark.parametrize("problem", ["bytes", "receipt"])
def test_query_and_capture_retry_reject_corrupt_archived_bindings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    problem: str,
) -> None:
    _install_mock(monkeypatch)
    _parse_ok(_cli(monkeypatch, capsys, tmp_path, "capture"))
    ledger = tmp_path / _LEDGER
    original = ledger.read_bytes()
    artifact = read_artifact_ledger(ledger)[0]
    raw = tmp_path / artifact.raw_path
    if problem == "bytes":
        raw.write_bytes(b"damaged archived data")
    else:
        [path] = raw.parent.glob(f"{artifact.sha256}.*.json")
        receipt = RawDocumentReceipt.model_validate_json(path.read_bytes())
        altered = receipt.model_copy(update={"url": receipt.url + ".not-pinned"})
        payload = canonical_json(altered)
        altered_path = path.with_name(
            f"{artifact.sha256}.{receipt.request_id}.{sha256(payload.encode()).hexdigest()[:16]}.json"
        )
        path.unlink()
        altered_path.write_text(payload + "\n", encoding="utf-8")
    assert _query(monkeypatch, capsys, tmp_path)[0] != 0
    assert _cli(monkeypatch, capsys, tmp_path, "capture")[0] != 0
    assert ledger.read_bytes() == original


@pytest.mark.parametrize(
    ("as_of", "quarter"),
    [
        ("2026-05-28T04:00:00", _QUARTER),
        ("2026-05-28T04:00:00Z", "2026q5"),
    ],
)
def test_query_rejects_naive_clock_and_invalid_quarter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    as_of: str,
    quarter: str,
) -> None:
    def unexpected_fetch(*_args: object) -> FetchedDocument:
        pytest.fail("CBO query must not open a network connector.")

    monkeypatch.setattr(DirectHTTPConnector, "fetch", unexpected_fetch)
    assert _query(monkeypatch, capsys, tmp_path, as_of=as_of, quarter=quarter)[0] != 0
