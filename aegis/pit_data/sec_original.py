"""Byte-exact derivation and offline verification of an EDGAR primary document."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from aegis.contracts import RawDocumentReceipt, canonical_json, canonical_sha256

from .archive import PITArchiveError
from .models import PITArtifact

ORIGINAL_PRIMARY_VERSION = "sec-sgml-primary-v1"
MAX_SUBMISSION_BYTES = 64 * 1024**2
_MAX_PRIMARY_BYTES = 25_000_000
_MAX_HEADERS = 1024**2
_MAX_DOCUMENT_HEADERS = 8192
_MAX_RECEIPT_BYTES = 32 * 1024
_SEC_EASTERN = ZoneInfo("America/New_York")
_HASH = re.compile(r"[0-9a-f]{64}")
_ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")
_DOCUMENT_BOUNDARY = re.compile(rb"^(<DOCUMENT>|</DOCUMENT>)\r?\n", re.M)
_TEXT_OPEN = re.compile(rb"^<TEXT>\r?\n", re.M)
_TEXT_CLOSE = re.compile(rb"^</TEXT>\r?$", re.M)
_XBRL_OPEN = re.compile(rb"<XBRL>\r?\n")
_XBRL_CLOSE = re.compile(rb"^</XBRL>\r?$", re.M)
_SEC_HEADER_CLOSE = re.compile(rb"^</SEC-HEADER>\r?\n", re.M)
_SEC_DOCUMENT_CLOSE = re.compile(rb"^</SEC-DOCUMENT>[ \t\r\n]*\Z", re.M)
_PRIMARY_RECEIPT_HASH = "original_primary_receipt_sha256"
_SUBMISSION_RECEIPT_HASH = "original_submission_receipt_sha256"
_RECEIPT_HASH_FIELDS = {_PRIMARY_RECEIPT_HASH, _SUBMISSION_RECEIPT_HASH}
_ORIGINAL_FIELDS = frozenset(
    {"original_submission_sha256", "original_primary_start", "original_primary_end"}
    | _RECEIPT_HASH_FIELDS
)


@dataclass(frozen=True)
class OriginalPrimary:
    body: bytes
    start: int
    end: int


def primary_url(cik: str, accession: str, document: str) -> str:
    root = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/"
    return root + quote(document, safe="")


def submission_url(cik: str, accession: str) -> str:
    return primary_url(cik, accession, accession + ".txt")


def _field(section: bytes, tag: bytes) -> bytes:
    pattern = re.compile(rb"^" + re.escape(tag) + rb"[ \t]*([^\r\n]*)\r?$", re.M)
    match = _one(pattern, section, 0, len(section))
    value = match[1].strip()
    if not value:
        raise PITArchiveError("missing or ambiguous SEC SGML identity field")
    return value


def _one(pattern: re.Pattern[bytes], body: bytes, start: int, end: int) -> re.Match[bytes]:
    matches = pattern.finditer(body, start, end)
    match = next(matches, None)
    if match is None or next(matches, None) is not None:
        raise PITArchiveError("missing or ambiguous SEC SGML wrapper")
    return match


def _check_header(
    header: bytes,
    *,
    accession: str,
    form: str,
    accepted_at: datetime | None,
    filed_at: datetime | None,
) -> None:
    if (
        re.match(
            rb"<SEC-DOCUMENT>" + re.escape(accession.encode("ascii")) + rb"\.txt(?:[ \t:]|\r?\n)",
            header,
        )
        is None
        or _field(header, b"ACCESSION NUMBER:") != accession.encode("ascii")
        or _field(header, b"CONFORMED SUBMISSION TYPE:") != form.encode("ascii")
    ):
        raise PITArchiveError("SEC complete submission does not match the filing accession or form")
    try:
        stamp = _field(header, b"<ACCEPTANCE-DATETIME>")
        filed = _field(header, b"FILED AS OF DATE:")
        if not re.fullmatch(rb"[0-9]{14}", stamp) or not re.fullmatch(rb"[0-9]{8}", filed):
            raise ValueError
        accepted_local = datetime.strptime(stamp.decode("ascii"), "%Y%m%d%H%M%S")
        filed_date = datetime.strptime(filed.decode("ascii"), "%Y%m%d").date()
    except ValueError as exc:
        raise PITArchiveError("invalid SEC SGML acceptance or filing timestamp") from exc
    if (
        accepted_at is None
        or accepted_at.utcoffset() is None
        or accepted_at.astimezone(_SEC_EASTERN).replace(tzinfo=None) != accepted_local
        or filed_at is None
        or filed_at.astimezone(UTC).date() != filed_date
    ):
        raise PITArchiveError(
            "SEC SGML acceptance or filing date does not match submissions metadata"
        )


def _documents(body: bytes, start: int, end: int) -> Iterator[tuple[int, int]]:
    opened = None
    after_document = start
    for boundary in _DOCUMENT_BOUNDARY.finditer(body, start, end):
        if boundary[1] == b"<DOCUMENT>":
            if opened is not None or body[after_document : boundary.start()].strip():
                raise PITArchiveError("unexpected content between SEC documents")
            opened = boundary.end()
        else:
            if opened is None:
                raise PITArchiveError("unexpected SEC document close")
            yield opened, boundary.start()
            opened = None
            after_document = boundary.end()
    if opened is not None or body[after_document:end].strip():
        raise PITArchiveError("incomplete SEC document sequence")


def _primary_range(body: bytes, start: int, end: int) -> tuple[int, int]:
    close = _one(_TEXT_CLOSE, body, start, end)
    if body[close.end() : end].strip():
        raise PITArchiveError("unexpected content after SEC primary text")
    end = close.start()
    wrapper = _XBRL_OPEN.match(body, start, end)
    if wrapper is not None:
        close = _one(_XBRL_CLOSE, body, wrapper.end(), end)
        if body[close.end() : end].strip():
            raise PITArchiveError("unexpected content after SEC primary XBRL")
        start, end = wrapper.end(), close.start()
    if not 0 < end - start <= _MAX_PRIMARY_BYTES:
        raise PITArchiveError("SEC primary document falls outside the size limit")
    return start, end


def extract_primary(
    body: bytes,
    *,
    accession: str,
    form: str,
    document: str,
    accepted_at: datetime | None,
    filed_at: datetime | None,
) -> OriginalPrimary:
    if not 0 < len(body) <= MAX_SUBMISSION_BYTES:
        raise PITArchiveError("SEC complete submission falls outside the size limit")
    if not _ACCESSION.fullmatch(accession) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9 /-]{0,31}", form
    ):
        raise PITArchiveError("invalid expected SEC accession or form")
    if not _FILENAME.fullmatch(document) or not document.lower().endswith((".htm", ".html")):
        raise PITArchiveError("SEC primary filename is not a supported HTML document")
    header_end = _one(_SEC_HEADER_CLOSE, body, 0, min(_MAX_HEADERS, len(body)))
    _check_header(
        body[: header_end.start()],
        accession=accession,
        form=form,
        accepted_at=accepted_at,
        filed_at=filed_at,
    )
    end = _one(_SEC_DOCUMENT_CLOSE, body, header_end.end(), len(body)).start()
    expected = document.encode("ascii")
    primary = None
    for start, stop in _documents(body, header_end.end(), end):
        text = _TEXT_OPEN.search(body, start, min(stop, start + _MAX_DOCUMENT_HEADERS))
        if text is None:
            raise PITArchiveError("SEC document has no bounded text section")
        headers = body[start : text.start()]
        if _field(headers, b"<FILENAME>") == expected:
            if primary is not None or _field(headers, b"<TYPE>") != form.encode("ascii"):
                raise PITArchiveError("SEC primary document is ambiguous or has a different form")
            primary = _primary_range(body, text.end(), stop)
    if primary is None:
        raise PITArchiveError("SEC complete submission is missing its primary document")
    start, end = primary
    return OriginalPrimary(body[start:end], start, end)


def has_original_primary(artifact: PITArtifact) -> bool:
    return artifact.parser_version == ORIGINAL_PRIMARY_VERSION or bool(
        _ORIGINAL_FIELDS.intersection(artifact.metadata)
    )


def original_submission_path(artifact: PITArtifact) -> Path:
    digest = artifact.metadata.get("original_submission_sha256")
    if not isinstance(digest, str) or not _HASH.fullmatch(digest):
        raise PITArchiveError("invalid original SEC submission hash")
    return Path("raw") / digest[:2] / f"{digest}.txt"


def _pinned_receipt(artifact: PITArtifact, *, submission: bool) -> tuple[Path, str, Path, str]:
    accession = artifact.accession or ""
    if not _ACCESSION.fullmatch(accession):
        raise PITArchiveError("invalid original SEC receipt accession")
    if submission:
        body = original_submission_path(artifact)
        request = f"submission-{accession}"
        digest = artifact.metadata.get(_SUBMISSION_RECEIPT_HASH)
    else:
        body = Path("raw") / artifact.sha256[:2] / f"{artifact.sha256}.html"
        request = f"filing-original-{accession}"
        digest = artifact.metadata.get(_PRIMARY_RECEIPT_HASH)
    if not isinstance(digest, str) or not _HASH.fullmatch(digest):
        raise PITArchiveError("invalid original SEC receipt hash")
    receipt = body.with_name(f"{body.stem}.{request}.{digest[:16]}.json")
    return body, request, receipt, digest


def original_receipt_path(artifact: PITArtifact, *, submission: bool) -> Path:
    return _pinned_receipt(artifact, submission=submission)[2]


@contextmanager
def _capture_directory(lake: Path, relative: Path) -> Iterator[int]:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(lake, flags)
    try:
        for part in relative.parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _read_regular(fd: int, name: str, maximum: int) -> bytes:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            raise PITArchiveError("SEC capture file is not a bounded regular file")
        data = stream.read(maximum + 1)
    if len(data) != info.st_size:
        raise PITArchiveError("SEC capture file size changed while reading")
    return data


def _read_capture(lake: Path, artifact: PITArtifact, *, submission: bool, url: str) -> bytes:
    body_path, request, receipt_path, receipt_hash = _pinned_receipt(
        artifact, submission=submission
    )
    connector = "sec-pit-v1" if submission else ORIGINAL_PRIMARY_VERSION
    media = "text/plain" if submission else "text/html"
    maximum = MAX_SUBMISSION_BYTES if submission else _MAX_PRIMARY_BYTES
    with _capture_directory(lake, body_path.parent) as fd:
        body = _read_regular(fd, body_path.name, maximum)
        if hashlib.sha256(body).hexdigest() != body_path.stem:
            raise PITArchiveError("SEC capture hash does not match its ledger")
        raw_receipt = _read_regular(fd, receipt_path.name, _MAX_RECEIPT_BYTES)
        receipt = RawDocumentReceipt.model_validate_json(raw_receipt)
        if (
            canonical_sha256(receipt) != receipt_hash
            or raw_receipt != (canonical_json(receipt) + "\n").encode()
            or receipt.fetched_at != artifact.ingested_at
            or receipt.source_id != "sec-edgar"
            or receipt.request_id != request
            or receipt.url != url
            or receipt.connector != connector
            or receipt.connector_version != connector
            or receipt.media_type != media
            or receipt.status_code != 200
            or receipt.content_hash != body_path.stem
            or receipt.byte_length != len(body)
            or Path(receipt.raw_uri).name != body_path.name
        ):
            raise PITArchiveError("pinned SEC capture receipt does not match its raw source")
    return body


def verify_original_primary(lake: Path, artifact: PITArtifact) -> bytes:
    accession = artifact.accession or ""
    document = artifact.metadata.get("primary_document")
    cik = artifact.metadata.get("cik")
    start = artifact.metadata.get("original_primary_start")
    end = artifact.metadata.get("original_primary_end")
    if (
        artifact.parser_version != ORIGINAL_PRIMARY_VERSION
        or not _ACCESSION.fullmatch(accession)
        or not isinstance(document, str)
        or not isinstance(cik, str)
        or not re.fullmatch(r"[0-9]{10}", cik)
        or not isinstance(artifact.form, str)
        or type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= MAX_SUBMISSION_BYTES
        or artifact.filed_at is None
        or artifact.accepted_at is None
        or artifact.filed_at
        != artifact.filed_at.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        or artifact.available_at != max(artifact.filed_at + timedelta(days=1), artifact.accepted_at)
    ):
        raise PITArchiveError("invalid original SEC filing derivation or cutoff")
    name = f"{artifact.sha256}.html"
    if Path(artifact.raw_path).name != name:
        raise PITArchiveError("derived SEC primary filename does not match its hash")
    try:
        original = _read_capture(
            lake,
            artifact,
            submission=True,
            url=submission_url(cik, accession),
        )
        extracted = extract_primary(
            original,
            accession=accession,
            form=artifact.form,
            document=document,
            accepted_at=artifact.accepted_at,
            filed_at=artifact.filed_at,
        )
        primary = _read_capture(
            lake,
            artifact,
            submission=False,
            url=primary_url(cik, accession, document),
        )
    except (OSError, ValidationError) as exc:
        raise PITArchiveError("cannot read original SEC submission, primary, or receipt") from exc
    if (extracted.start, extracted.end) != (start, end) or extracted.body != primary:
        raise PITArchiveError("SEC primary bytes do not match their recorded submission derivation")
    return primary


def retain_original_capture(lake: Path, first: PITArtifact, current: PITArtifact) -> PITArtifact:
    # A repeat fetch has new receipts. Every other field must describe the same capture.
    ignored = {"ingested_at", "metadata", "raw_path"}
    if (
        first.model_dump(exclude=ignored) != current.model_dump(exclude=ignored)
        or Path(first.raw_path).name != Path(current.raw_path).name
        or {k: v for k, v in first.metadata.items() if k not in _RECEIPT_HASH_FIELDS}
        != {k: v for k, v in current.metadata.items() if k not in _RECEIPT_HASH_FIELDS}
    ):
        raise PITArchiveError(f"conflicting immutable artifact: {current.artifact_id}")
    verify_original_primary(lake, first)
    return first
