"""Capture and replay the original CBO quarterly forecast CSV vintages."""

from __future__ import annotations

import csv
import fcntl
import hashlib
import io
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from aegis.contracts import (
    FetchedDocument,
    RawDocumentReceipt,
    SourceManifest,
    SourceRequest,
    canonical_json,
)
from aegis.contracts.artifacts import canonical_sha256
from aegis.sources.adapters import ConnectorUnavailable, DirectHTTPConnector
from aegis.sources.raw_store import RawStore, RawStoreError

from .archive import PITArchiveError, append_artifacts
from .models import PITArtifact

_COMMIT = "4b38d1b60ed63dc937d62613dd442278690a2ca1"
# The source repository launched on May 27, 2026. Use the end of that local day.
_AVAILABLE_AT = datetime(2026, 5, 28, 4, tzinfo=UTC)
_SOURCE_ID = "cbo-quarterly-projections"
_PARSER = "cbo-quarterly-v1"
_LEDGER = Path("normalized/cbo_vintages.jsonl")
_MAX_BODY_BYTES = 5_000_000
_MAX_RECEIPT_BYTES = 64 * 1024
_MAX_LEDGER_BYTES = 16 * 1024
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_READ_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
_QUARTER = re.compile(r"(?!0000)[0-9]{4}q[1-4]")
_DECIMAL = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_HEADER = ["date", "variable", "value", "estimate_type"]
_UNITS = {
    "real_gdp_pct_change": "percent_annualized",
    "unemployment_rate": "percent",
    "treasury_note_rate_10yr": "percent",
}
_SUFFIXES = {"text/csv": ".csv", "text/plain": ".txt", "application/octet-stream": ".bin"}
_MANIFEST = SourceManifest(
    source_id=_SOURCE_ID,
    display_name="Congressional Budget Office quarterly economic projections",
    source_type="official_web",
    domains=["raw.githubusercontent.com"],
    live_safe=True,
    historical_safe=False,
    point_in_time_safe=True,
    requires_auth=False,
    licence_classification="public_domain",
    minimum_interval_seconds=0,
    max_pages_per_job=3,
    max_depth=0,
    retention_policy="immutable",
    parser_profile=_PARSER,
    reliability_prior=1.0,
    version=_COMMIT,
)


@dataclass(frozen=True)
class _Vintage:
    vintage: str
    report_date: date
    report_id: str
    sha256: str

    @property
    def source_path(self) -> str:
        return f"data/economic/economic_projections/quarterly_{self.vintage}.csv"

    @property
    def source_url(self) -> str:
        return f"https://raw.githubusercontent.com/US-CBO/cbo-data/{_COMMIT}/{self.source_path}"

    @property
    def report_url(self) -> str:
        return f"https://www.cbo.gov/publication/{self.report_id}"

    @property
    def request_id(self) -> str:
        return f"cbo-quarterly-{self.vintage}"


_VINTAGES = (
    _Vintage(
        "2025-01",
        date(2025, 1, 17),
        "60870",
        "d62a6138d19d14d9fec117742683edb716f3810de302950d20592384b92523ea",
    ),
    _Vintage(
        "2025-09",
        date(2025, 9, 12),
        "61236",
        "31c2986c194dd83ea188399961dfc87c6c694adbde13e6a102c934bef439591c",
    ),
    _Vintage(
        "2026-02",
        date(2026, 2, 11),
        "61882",
        "eda9f9eb6607461621504a973ff7609ef627ccfd02d8096219843efccf55ca7f",
    ),
)


class CBOArchiveError(ValueError):
    """A pinned CBO capture could not be acquired or verified."""


class CBOProjection(BaseModel):
    """An exact projected value and its location in a pinned quarterly CSV."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    quarter: str
    series_id: str
    value: Decimal
    unit: str
    vintage: str
    available_at: AwareDatetime
    raw_sha256: str
    csv_line: int
    source_url: str
    report_date: date
    report_url: str


def _check_body(body: bytes, pin: _Vintage) -> None:
    if len(body) > _MAX_BODY_BYTES or hashlib.sha256(body).hexdigest() != pin.sha256:
        raise CBOArchiveError(f"CBO raw SHA-256 or size mismatch for {pin.vintage}")


def _projected_rows(body: bytes, pin: _Vintage) -> tuple[CBOProjection, ...]:
    rows: list[CBOProjection] = []
    seen: set[tuple[str, str, str]] = set()
    try:
        reader = csv.reader(io.StringIO(body.decode("utf-8"), newline=""), strict=True)
        if next(reader, None) != _HEADER:
            raise CBOArchiveError(f"invalid CBO CSV header for {pin.vintage}")
        for fields in reader:
            line = reader.line_num
            if len(fields) != len(_HEADER):
                raise CBOArchiveError(f"invalid CBO CSV row for {pin.vintage}, line {line}")
            quarter, series, value, estimate = fields
            if not _QUARTER.fullmatch(quarter) or estimate not in {"actual", "projected"}:
                raise CBOArchiveError(f"invalid CBO CSV row for {pin.vintage}, line {line}")
            if series not in _UNITS:
                continue
            cell = (quarter, series, estimate)
            if cell in seen:
                raise CBOArchiveError(f"duplicate CBO cell for {pin.vintage}, line {line}")
            seen.add(cell)
            if not _DECIMAL.fullmatch(value):
                raise CBOArchiveError(f"invalid CBO decimal for {pin.vintage}, line {line}")
            if estimate == "projected":
                rows.append(
                    CBOProjection(
                        quarter=quarter,
                        series_id=series,
                        value=Decimal(value),
                        unit=_UNITS[series],
                        vintage=pin.vintage,
                        available_at=_AVAILABLE_AT,
                        raw_sha256=pin.sha256,
                        csv_line=line,
                        source_url=pin.source_url,
                        report_date=pin.report_date,
                        report_url=pin.report_url,
                    )
                )
    except (UnicodeError, csv.Error) as exc:
        raise CBOArchiveError(f"invalid CBO CSV for {pin.vintage}") from exc
    return tuple(rows)


def _source_suffix(record: FetchedDocument | RawDocumentReceipt, pin: _Vintage) -> str:
    suffix = _SUFFIXES.get(record.media_type.split(";", 1)[0].lower())
    if (
        record.source_id != _SOURCE_ID
        or record.request_id != pin.request_id
        or record.url != pin.source_url
        or record.connector != "direct-http"
        or record.connector_version != "direct-http-v1"
        or record.status_code != 200
        or suffix is None
    ):
        raise CBOArchiveError(f"CBO source identity mismatch for {pin.vintage}")
    return suffix


def _fetch(pin: _Vintage) -> FetchedDocument:
    request = SourceRequest(
        case_id=pin.request_id,
        entity_ids=["US"],
        information_type="economic_projections",
        query=pin.source_path,
        as_of=datetime.now(UTC),
        mode="live_research",
        max_sources=1,
        max_cost_usd=0.0,
    )
    connector = DirectHTTPConnector(lambda _request, _manifest: pin.source_url)
    try:
        document = connector.fetch(request, _MANIFEST, pin.request_id)
    except (ConnectorUnavailable, httpx.HTTPError, ValueError) as exc:
        raise CBOArchiveError(f"CBO HTTPS capture failed for {pin.vintage}") from exc
    _source_suffix(document, pin)
    _check_body(document.body, pin)
    _projected_rows(document.body, pin)
    return document


def _artifact(pin: _Vintage, receipt: RawDocumentReceipt) -> PITArtifact:
    return PITArtifact(
        artifact_id=pin.request_id,
        source=_SOURCE_ID,
        source_record_id=pin.vintage,
        entity_id="US",
        artifact_type="economic_projection_vintage",
        available_at=_AVAILABLE_AT,
        ingested_at=receipt.fetched_at,
        raw_path=receipt.raw_uri,
        sha256=pin.sha256,
        parser_version=_PARSER,
        metadata={
            "vintage": pin.vintage,
            "report_date": pin.report_date.isoformat(),
            "report_url": pin.report_url,
            "source_url": pin.source_url,
            "source_commit": _COMMIT,
            "source_path": pin.source_path,
            "raw_receipt_sha256": canonical_sha256(receipt),
        },
    )


@contextmanager
def _directory(lake: Path, relative: Path, *, create: bool = False) -> Iterator[int]:
    current = os.open(lake, _DIRECTORY_FLAGS)
    try:
        for component in relative.parts:
            if create:
                with suppress(FileExistsError):
                    os.mkdir(component, dir_fd=current)
            child = os.open(component, _DIRECTORY_FLAGS, dir_fd=current)
            os.close(current)
            current = child
        yield current
    finally:
        os.close(current)


def _read_regular(directory: int, name: str, limit: int) -> bytes:
    with os.fdopen(os.open(name, _READ_FLAGS, dir_fd=directory), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise CBOArchiveError("CBO archive paths must be regular files")
        if info.st_size > limit:
            raise CBOArchiveError("CBO archive file exceeds its size limit")
        payload = stream.read(limit + 1)
        if len(payload) > limit:
            raise CBOArchiveError("CBO archive file exceeds its size limit")
        return payload


def _receipt_name(pin: _Vintage, digest: str) -> str:
    return f"{pin.sha256}.{pin.request_id}.{digest[:16]}.json"


def _archived_body(lake: Path, pin: _Vintage, artifact: PITArtifact) -> bytes:
    digest = artifact.metadata.get("raw_receipt_sha256")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise CBOArchiveError(f"invalid CBO receipt digest for {pin.vintage}")
    original = Path(artifact.raw_path)
    relative = Path("raw") / pin.sha256[:2]
    try:
        with _directory(lake, relative) as directory:
            receipt = RawDocumentReceipt.model_validate_json(
                _read_regular(directory, _receipt_name(pin, digest), _MAX_RECEIPT_BYTES)
            )
            suffix = _source_suffix(receipt, pin)
            if (
                not original.is_absolute()
                or original.parts[-3:] != (*relative.parts, f"{pin.sha256}{suffix}")
                or artifact != _artifact(pin, receipt)
                or receipt.content_hash != pin.sha256
            ):
                raise CBOArchiveError(f"CBO retrieval receipt or ledger mismatch for {pin.vintage}")
            body = _read_regular(directory, original.name, _MAX_BODY_BYTES)
    except (OSError, ValidationError) as exc:
        raise CBOArchiveError(f"cannot read CBO capture or receipt for {pin.vintage}") from exc
    if len(body) != receipt.byte_length:
        raise CBOArchiveError(f"CBO raw length disagrees with receipt for {pin.vintage}")
    _check_body(body, pin)
    return body


def _read_ledger(lake: Path) -> tuple[PITArtifact, ...]:
    try:
        with _directory(lake, _LEDGER.parent) as directory:
            content = _read_regular(directory, _LEDGER.name, _MAX_LEDGER_BYTES)
        rows = tuple(PITArtifact.model_validate_json(line) for line in content.splitlines())
    except FileNotFoundError:
        return ()
    except (OSError, ValidationError) as exc:
        raise CBOArchiveError("cannot read the CBO vintage ledger") from exc
    indexed = {row.source_record_id: row for row in rows}
    if len(rows) != len(_VINTAGES) or set(indexed) != {pin.vintage for pin in _VINTAGES}:
        raise CBOArchiveError("CBO vintage ledger does not contain the exact pinned batch")
    return tuple(indexed[pin.vintage] for pin in _VINTAGES)


def _install_raw_file(source: Path, directory: int, payload: bytes, limit: int) -> None:
    if len(payload) > limit:
        raise CBOArchiveError("CBO archive file exceeds its size limit")
    try:
        os.link(source, source.name, dst_dir_fd=directory)
    except FileExistsError as exc:
        if _read_regular(directory, source.name, limit) != payload:
            raise CBOArchiveError(
                "existing CBO raw file disagrees with the staged capture"
            ) from exc


def _install_raw_capture(
    lake: Path, store: RawStore, pin: _Vintage, document: FetchedDocument
) -> PITArtifact:
    staged = store.commit(document)
    body = Path(staged.raw_uri)
    relative = Path("raw") / pin.sha256[:2]
    receipt = staged.model_copy(update={"raw_uri": (lake / relative / body.name).as_posix()})
    metadata = (canonical_json(receipt) + "\n").encode("utf-8")
    metadata_path = body.with_name(_receipt_name(pin, canonical_sha256(receipt)))
    metadata_path.write_bytes(metadata)
    with _directory(lake, relative, create=True) as directory:
        _install_raw_file(body, directory, document.body, _MAX_BODY_BYTES)
        _install_raw_file(metadata_path, directory, metadata, _MAX_RECEIPT_BYTES)
    return _artifact(pin, receipt)


def _publish_batch(root: Path, ledger_directory: int) -> tuple[PITArtifact, ...]:
    documents = tuple(_fetch(pin) for pin in _VINTAGES)
    # Shared stores only read and write inside private staging directories.
    with (
        _directory(root, Path("raw"), create=True),
        TemporaryDirectory(dir=root / "raw", prefix=".cbo-") as raw_stage,
        TemporaryDirectory(dir=root / _LEDGER.parent, prefix=".cbo-") as ledger_stage,
    ):
        store = RawStore(raw_stage)
        artifacts = tuple(
            _install_raw_capture(root, store, pin, document)
            for pin, document in zip(_VINTAGES, documents, strict=True)
        )
        for pin, artifact in zip(_VINTAGES, artifacts, strict=True):
            _archived_body(root, pin, artifact)
        staged_ledger = Path(ledger_stage) / _LEDGER.name
        batch = append_artifacts(staged_ledger, artifacts)
        if staged_ledger.stat().st_size > _MAX_LEDGER_BYTES:
            raise CBOArchiveError("CBO archive file exceeds its size limit")
        os.link(staged_ledger, _LEDGER.name, dst_dir_fd=ledger_directory)
        os.fsync(ledger_directory)
        return batch


def capture_cbo_vintages(lake: str | Path) -> tuple[PITArtifact, ...]:
    """Acquire exactly the pinned batch or verify and reuse its original capture."""
    root = Path(lake).resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
        with _directory(root, _LEDGER.parent, create=True) as directory:
            # This lock coordinates live captures. Readers see publication in one atomic link.
            lock = os.open(
                _LEDGER.with_suffix(".capture.lock").name,
                os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
                dir_fd=directory,
            )
            try:
                if not stat.S_ISREG(os.fstat(lock).st_mode):
                    raise CBOArchiveError("CBO capture lock must be a regular file")
                fcntl.flock(lock, fcntl.LOCK_EX)
                existing = _read_ledger(root)
                if existing:
                    for pin, artifact in zip(_VINTAGES, existing, strict=True):
                        _projected_rows(_archived_body(root, pin, artifact), pin)
                    return existing

                return _publish_batch(root, directory)
            finally:
                os.close(lock)
    except (OSError, PITArchiveError, RawStoreError) as exc:
        raise CBOArchiveError("cannot publish the CBO vintage batch") from exc


def query_cbo_vintages(
    lake: str | Path, *, as_of: datetime, quarter: str
) -> tuple[CBOProjection, ...]:
    """Read all eligible forecast vintages for a quarter, with no network access."""
    if as_of.utcoffset() is None:
        raise CBOArchiveError("CBO query requires a timezone-aware as-of timestamp")
    if not _QUARTER.fullmatch(quarter):
        raise CBOArchiveError("CBO query quarter must use YYYYqN with N from 1 to 4")
    if as_of < _AVAILABLE_AT:
        return ()
    root = Path(lake).resolve()
    artifacts = _read_ledger(root)
    if not artifacts:
        return ()
    return tuple(
        row
        for pin, artifact in zip(_VINTAGES, artifacts, strict=True)
        for row in _projected_rows(_archived_body(root, pin, artifact), pin)
        if row.quarter == quarter
    )
