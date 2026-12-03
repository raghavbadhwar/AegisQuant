"""Quiesced, offline snapshots of one terminal workspace and its SEC filing archive."""

from __future__ import annotations

import ctypes
import errno
import os
import re
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, BinaryIO, Final, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from aegis.contracts import RawDocumentReceipt, canonical_json, canonical_sha256
from aegis.contracts._base import normalize_ticker
from aegis.fundamentals.review_backup import verify_review_backup
from aegis.harness.desk_checkpoint import MAX_CHECKPOINT_BYTES, DeskCheckpoint, DeskCheckpointError
from aegis.harness.model_desk import DeskReceipt, verify_desk_receipt
from aegis.pit_data.archive import PITArchiveError, read_artifact_ledger
from aegis.pit_data.models import PITArtifact
from aegis.pit_data.sec_original import (
    has_original_primary,
    original_receipt_path,
    original_submission_path,
    verify_original_primary,
)
from apps.terminal_desk import (
    FILING_DESK_JOURNAL_DIRECTORY,
    FILING_DESK_RECOVERY_DDL,
    decode_published_evidence,
    iter_filing_desk_recoveries,
    unreserved_filing_desk_journals,
)
from apps.terminal_runs import _decode

ArchiveKind = Literal["archived", "synthetic"]
_SCHEMA: Final = "aegis-terminal-workspace-v1"
_STATE = ("reviews.sqlite", "watchlist.sqlite", "paper-runs.sqlite", "filing-desk.sqlite")
_LEDGER = "normalized/artifact_ledger.jsonl"
_OPTIONAL = frozenset({f"state/{name}" for name in _STATE} | {f"archive/{_LEDGER}"})
_ROOTS = {"archive", "state"}
_MAX_MANIFEST = 2 * 1024**2
_MAX_FILES = 4096
_MAX_FILE = 256 * 1024**2
_MAX_TOTAL = 2 * 1024**3
_CHUNK = 1024**2
_HEX = re.compile(r"[0-9a-f]{64}")
_ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_OPERATION_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_JOURNAL = re.compile(rf"state/{FILING_DESK_JOURNAL_DIRECTORY}/[0-9a-f]{{64}}\.jsonl")
_RAW_NAME = re.compile(
    r"(?P<digest>[0-9a-f]{64})\.(?:html|txt|(?:filing-(?:original-)?|submission-)"
    r"[0-9]{10}-[0-9]{2}-[0-9]{6}\.[0-9a-f]{16}\.json)"
)
_Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

_TABLES = {
    "watchlist": "CREATE TABLE watchlist (ticker TEXT PRIMARY KEY)",
    "saved_paper_runs": """CREATE TABLE saved_paper_runs (
        run_id TEXT PRIMARY KEY, operation_id TEXT UNIQUE NOT NULL, created_at TEXT NOT NULL,
        receipt_json TEXT NOT NULL, receipt_hash TEXT NOT NULL
    )""",
    "filing_desk_receipts": """CREATE TABLE filing_desk_receipts (
        receipt_hash TEXT PRIMARY KEY NOT NULL, evidence_json TEXT NOT NULL,
        receipt_json TEXT NOT NULL
    )""",
    "filing_desk_operations": """CREATE TABLE filing_desk_operations (
        operation_id TEXT PRIMARY KEY NOT NULL, command_hash TEXT NOT NULL,
        receipt_hash TEXT REFERENCES filing_desk_receipts(receipt_hash)
    )""",
    "filing_desk_recovery": FILING_DESK_RECOVERY_DDL,
    "thesis_versions": """CREATE TABLE thesis_versions (
        thesis_id TEXT PRIMARY KEY, ticker TEXT NOT NULL, version INTEGER NOT NULL,
        as_of TEXT NOT NULL, thesis_json TEXT NOT NULL, record_hash TEXT NOT NULL,
        UNIQUE(ticker, version)
    )""",
    "thesis_approvals": """CREATE TABLE thesis_approvals (
        operation_id TEXT PRIMARY KEY,
        thesis_id TEXT NOT NULL UNIQUE REFERENCES thesis_versions(thesis_id),
        request_hash TEXT NOT NULL, approval_json TEXT NOT NULL, record_hash TEXT NOT NULL
    )""",
}


class WorkspaceBackupError(ValueError):
    """A workspace path, inventory or publication did not meet the recovery contract."""


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    path: str
    size: Annotated[int, Field(ge=0, le=_MAX_FILE)]
    sha256: _Digest


class _Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["aegis-terminal-workspace-v1"]
    archive_kind: ArchiveKind
    absent: Annotated[list[str], Field(max_length=len(_OPTIONAL))]
    files: Annotated[list[_Entry], Field(max_length=_MAX_FILES)]


@dataclass(frozen=True)
class WorkspaceBackupReceipt:
    schema_version: str
    manifest_sha256: str
    file_count: int
    total_bytes: int


class _Budget:
    def __init__(self) -> None:
        self.bytes = 0
        self.files = 0

    def reserve(self, size: int) -> None:
        self.bytes += size
        self.files += 1
        if size > _MAX_FILE or self.bytes > _MAX_TOTAL or self.files > _MAX_FILES:
            raise WorkspaceBackupError("Workspace payload exceeds its file or size limits.")


def _kind(path: Path) -> int | None:
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return None


def _directory(path: Path) -> None:
    mode = _kind(path)
    if mode is None or not stat.S_ISDIR(mode):
        raise WorkspaceBackupError("A workspace directory is missing or is not a real directory.")


def _regular(path: Path) -> int:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise WorkspaceBackupError("Workspace payload paths must be regular files.")
    return info.st_size


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


@contextmanager
def _open_directory(root: int, relative: str) -> Iterator[int]:
    current = os.dup(root)
    try:
        for component in relative.split("/") if relative else ():
            if component in {"", ".", ".."}:
                raise WorkspaceBackupError("Invalid relative workspace directory.")
            child = os.open(component, _DIR_FLAGS, dir_fd=current)
            os.close(current)
            current = child
        yield current
    finally:
        os.close(current)


@contextmanager
def _open_root(path: Path) -> Iterator[int]:
    base = os.open("/", _DIR_FLAGS)
    try:
        with _open_directory(base, os.path.abspath(path).lstrip("/")) as root:
            yield root
    finally:
        os.close(base)


@contextmanager
def _open_file(root: int, relative: str) -> Iterator[BinaryIO]:
    parent, _, leaf = relative.rpartition("/")
    if leaf in {"", ".", ".."}:
        raise WorkspaceBackupError("Invalid relative workspace file.")
    with (
        _open_directory(root, parent) as directory,
        os.fdopen(os.open(leaf, _FILE_FLAGS, dir_fd=directory), "rb") as stream,
    ):
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise WorkspaceBackupError("Workspace payload paths must be regular files.")
        yield stream


def _size(root: int, relative: str) -> int:
    with _open_file(root, relative) as stream:
        return os.fstat(stream.fileno()).st_size


def _allowed_file(path: str) -> bool:
    if path in _OPTIONAL or _JOURNAL.fullmatch(path) is not None:
        return True
    pieces = path.split("/")
    if len(pieces) != 4 or pieces[:2] != ["archive", "raw"]:
        return False
    matched = _RAW_NAME.fullmatch(pieces[3])
    return matched is not None and matched["digest"][:2] == pieces[2]


def _expected_directories(paths: set[str]) -> set[str]:
    return _ROOTS | {
        parent.as_posix() for path in paths for parent in Path(path).parents if parent.parts
    }


def _inventory(root: int, files: set[str]) -> None:
    directories = _expected_directories(files)
    observed: set[str] = set()
    seen_dirs: set[str] = set()
    remaining = [""]
    while remaining:
        parent = remaining.pop()
        with _open_directory(root, parent) as directory, os.scandir(directory) as entries:
            for entry in entries:
                rel = f"{parent}/{entry.name}" if parent else entry.name
                if rel in directories:
                    if not entry.is_dir(follow_symlinks=False):
                        raise WorkspaceBackupError(
                            "Workspace bundle contains an invalid directory."
                        )
                    seen_dirs.add(rel)
                    remaining.append(rel)
                elif rel in files or rel == "manifest.json":
                    if not entry.is_file(follow_symlinks=False):
                        raise WorkspaceBackupError("Workspace bundle contains a nonregular file.")
                    observed.add(rel)
                else:
                    raise WorkspaceBackupError("Unexpected path in workspace bundle.")
    if observed != files | {"manifest.json"} or seen_dirs != directories:
        raise WorkspaceBackupError("Workspace directory contents do not match the manifest.")


def _read_limited(root: int, relative: str, maximum: int) -> bytes:
    with _open_file(root, relative) as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > maximum:
            raise WorkspaceBackupError("A workspace metadata file exceeds its size limit.")
        body = stream.read(size + 1)
    if len(body) != size:
        raise WorkspaceBackupError("Workspace input changed while it was read.")
    return body


def _manifest_bytes(manifest: _Manifest) -> bytes:
    return (canonical_json(manifest) + "\n").encode()


def _load_manifest(
    root: int, expected_sha256: str | None
) -> tuple[_Manifest, WorkspaceBackupReceipt]:
    raw = _read_limited(root, "manifest.json", _MAX_MANIFEST)
    digest = sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise WorkspaceBackupError("The workspace manifest SHA-256 does not match.")
    manifest = _Manifest.model_validate_json(raw)
    names = [item.path for item in manifest.files]
    paths = set(names)
    if (
        names != sorted(paths)
        or not all(_allowed_file(path) for path in paths)
        or any(
            item.size > MAX_CHECKPOINT_BYTES and _JOURNAL.fullmatch(item.path) is not None
            for item in manifest.files
        )
        or manifest.absent != sorted(_OPTIONAL - paths)
        or raw != _manifest_bytes(manifest)
    ):
        raise WorkspaceBackupError("Invalid workspace manifest paths or encoding.")
    aggregate = sum(item.size for item in manifest.files)
    if aggregate > _MAX_TOTAL:
        raise WorkspaceBackupError("Workspace payload exceeds its total size limit.")
    _inventory(root, paths)
    return manifest, WorkspaceBackupReceipt(_SCHEMA, digest, len(paths), aggregate)


def _fingerprint(root: Path, relative: str) -> _Entry:
    path = root / relative
    size = _regular(path)
    if size > _MAX_FILE:
        raise WorkspaceBackupError("Workspace payload file exceeds its size limit.")
    digest = sha256()
    remaining = size
    with path.open("rb") as stream:
        while block := stream.read(_CHUNK):
            remaining -= len(block)
            if remaining < 0:
                raise WorkspaceBackupError("Workspace input changed while it was read.")
            digest.update(block)
    if remaining:
        raise WorkspaceBackupError("Workspace input changed while it was read.")
    return _Entry(path=relative, size=size, sha256=digest.hexdigest())


def _mkdir(root: Path, where: Path) -> None:
    for name in where.relative_to(root).parts:
        root /= name
        root.mkdir(mode=0o700, exist_ok=True)
        _directory(root)


def _copy_file(source: int, relative: str, root: Path, size: int, *, journal: bool = False) -> None:
    destination = root / relative
    _mkdir(root, destination.parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    with (
        _open_file(source, relative) as stream,
        os.fdopen(os.open(destination, flags, 0o600), "wb") as output,
    ):
        info = os.fstat(stream.fileno())
        if info.st_size != size:
            raise WorkspaceBackupError("Workspace input changed before it was read.")
        if journal and (
            info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or size > MAX_CHECKPOINT_BYTES
        ):
            raise WorkspaceBackupError("A filing desk journal is not private and bounded.")
        remaining = size
        while remaining:
            block = stream.read(min(_CHUNK, remaining))
            if not block:
                raise WorkspaceBackupError("Workspace input changed while it was read.")
            output.write(block)
            remaining -= len(block)
        if stream.read(1):
            raise WorkspaceBackupError("Workspace input changed while it was read.")


def _readonly(path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    query = "mode=ro&immutable=1" if immutable else "mode=ro"
    connection = sqlite3.connect(f"{path.absolute().as_uri()}?{query}", uri=True)
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA trusted_schema = OFF")
    return connection


def _snapshot_database(source: Path, destination: Path, budget: _Budget) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = source.with_name(source.name + suffix)
        if _kind(sidecar) is not None:
            _regular(sidecar)
    destination.touch(mode=0o600, exist_ok=False)
    with closing(_readonly(source)) as original, closing(sqlite3.connect(destination)) as snapshot:
        pages = int(original.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(original.execute("PRAGMA page_size").fetchone()[0])
        projection = pages * page_size
        if budget.files >= _MAX_FILES or projection > min(_MAX_FILE, _MAX_TOTAL - budget.bytes):
            raise WorkspaceBackupError("Workspace SQLite snapshot exceeds its size limit.")

        def check_progress(status: int, _remaining: int, total: int) -> None:
            if status in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise WorkspaceBackupError("The SQLite source must be quiesced before backup.")
            if total * page_size > min(_MAX_FILE, _MAX_TOTAL - budget.bytes):
                raise WorkspaceBackupError("Workspace SQLite snapshot exceeds its size limit.")

        original.backup(snapshot, pages=128, progress=check_progress)
        if snapshot.execute("PRAGMA journal_mode = DELETE").fetchone() != ("delete",):
            raise WorkspaceBackupError("SQLite snapshot could not be made standalone.")
    budget.reserve(_regular(destination))


def _filing_url(artifact: PITArtifact) -> str:
    cik = artifact.metadata.get("cik")
    document = artifact.metadata.get("primary_document")
    accession = artifact.accession
    if (
        artifact.source != "SEC_EDGAR"
        or artifact.artifact_type != "filing"
        or not isinstance(cik, str)
        or re.fullmatch(r"[0-9]{10}", cik) is None
        or accession is None
        or _ACCESSION.fullmatch(accession) is None
        or artifact.security_id != f"sec:{cik}"
        or artifact.artifact_id != f"sec:{cik}:{accession}"
        or artifact.source_record_id != accession
        or not isinstance(document, str)
        or not document
    ):
        raise WorkspaceBackupError("The terminal archive contains an invalid SEC filing identity.")
    return (
        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/"
        + quote(document, safe="")
    )


def _body_path(artifact: PITArtifact) -> str:
    digest = artifact.sha256
    name = Path(artifact.raw_path).name
    if name not in {f"{digest}.html", f"{digest}.txt"}:
        raise WorkspaceBackupError("An archived filing's body name does not match its hash.")
    return f"raw/{digest[:2]}/{name}"


def _receipt_paths(source: int, artifact: PITArtifact) -> Iterator[str]:
    digest = artifact.sha256
    parent = f"raw/{digest[:2]}"
    prefix = f"{digest}.filing-{artifact.accession}."
    with _open_directory(source, parent) as directory, os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.startswith(prefix) and re.fullmatch(
                r"[0-9a-f]{16}\.json", entry.name.removeprefix(prefix)
            ):
                yield f"{parent}/{entry.name}"


def _original_filing_paths(artifact: PITArtifact) -> tuple[str, str, str]:
    return (
        original_submission_path(artifact).as_posix(),
        original_receipt_path(artifact, submission=True).as_posix(),
        original_receipt_path(artifact, submission=False).as_posix(),
    )


def _check_filing_headers(receipt: RawDocumentReceipt) -> None:
    if any(
        key.lower() not in {"content-type", "content-length", "etag", "last-modified", "date"}
        for key in receipt.headers
    ):
        raise WorkspaceBackupError("An archived retrieval receipt has unexpected headers.")


def _filing_files(archive: Path, source: int, artifact: PITArtifact) -> set[str]:
    url = _filing_url(artifact)
    digest = artifact.sha256
    relative = _body_path(artifact)
    if has_original_primary(artifact):
        try:
            submission, raw_receipt, primary_receipt = _original_filing_paths(artifact)
            verify_original_primary(archive, artifact)
        except PITArchiveError as exc:
            raise WorkspaceBackupError(
                "An archived original SEC filing failed verification."
            ) from exc
        for path in (raw_receipt, primary_receipt):
            _check_filing_headers(
                RawDocumentReceipt.model_validate_json(_read_limited(source, path, _MAX_MANIFEST))
            )
        return {relative, submission, raw_receipt, primary_receipt}
    name = Path(relative).name
    fingerprint = _fingerprint(archive, relative)
    if fingerprint.sha256 != digest:
        raise WorkspaceBackupError("An archived filing body does not match its recorded hash.")
    matches: set[str] = set()
    for path in _receipt_paths(source, artifact):
        suffix = path.rsplit(".", 2)[1]
        receipt = RawDocumentReceipt.model_validate_json(_read_limited(source, path, _MAX_MANIFEST))
        if (
            receipt.source_id != "sec-edgar"
            or receipt.request_id != f"filing-{artifact.accession}"
            or receipt.url != url
            or receipt.content_hash != digest
            or receipt.byte_length != fingerprint.size
            or Path(receipt.raw_uri).name != name
        ):
            continue
        if canonical_sha256(receipt)[:16] != suffix:
            raise WorkspaceBackupError("An archived filing retrieval receipt hash does not match.")
        _check_filing_headers(receipt)
        matches.add(path)
        if len(matches) >= _MAX_FILES:
            raise WorkspaceBackupError("Too many retrieval receipts in the filing archive.")
    if not matches:
        raise WorkspaceBackupError("An archived filing is missing its matching retrieval receipt.")
    return {relative, *matches}


def _archive_files(archive: Path) -> set[str]:
    _directory(archive)
    if _kind(archive / "normalized") is None:
        return set()
    _directory(archive / "normalized")
    ledger = archive / _LEDGER
    if _kind(ledger) is None:
        return set()
    if _regular(ledger) > _MAX_FILE:
        raise WorkspaceBackupError("The filing ledger exceeds its size limit.")
    paths = {_LEDGER}
    with _open_root(archive) as source:
        for artifact in read_artifact_ledger(ledger):
            paths.update(_filing_files(archive, source, artifact))
            if len(paths) > _MAX_FILES:
                raise WorkspaceBackupError("Too many source files in the filing archive.")
    return paths


def _copy_archive(source: int, staged_archive: Path, budget: _Budget) -> set[str]:
    try:
        ledger_size = _size(source, _LEDGER)
    except FileNotFoundError:
        return set()
    budget.reserve(ledger_size)
    _copy_file(source, _LEDGER, staged_archive, ledger_size)
    candidates: dict[str, int] = {}
    for artifact in read_artifact_ledger(staged_archive / _LEDGER):
        _filing_url(artifact)
        relative = _body_path(artifact)
        _reserve_archive_file(source, relative, candidates, budget)
        if has_original_primary(artifact):
            try:
                for path in _original_filing_paths(artifact):
                    _reserve_archive_file(source, path, candidates, budget)
            except (PITArchiveError, OSError) as exc:
                raise WorkspaceBackupError(
                    "An archived original SEC filing is incomplete."
                ) from exc
        else:
            for receipt in _receipt_paths(source, artifact):
                _reserve_archive_file(source, receipt, candidates, budget)

    # Reserve the entire discovered archive before reading any raw body or receipt.
    for relative, size in sorted(candidates.items()):
        _copy_file(source, relative, staged_archive, size)
    verified = _archive_files(staged_archive)
    for relative in candidates.keys() - verified:
        (staged_archive / relative).unlink()
    return verified


def _reserve_archive_file(
    source: int, relative: str, candidates: dict[str, int], budget: _Budget
) -> None:
    if relative not in candidates:
        size = _size(source, relative)
        budget.reserve(size)
        candidates[relative] = size


def _table_signature(connection: sqlite3.Connection, table: str) -> tuple[object, ...]:
    columns = tuple(connection.execute("SELECT * FROM pragma_table_xinfo(?)", (table,)))
    foreign_keys = tuple(connection.execute("SELECT * FROM pragma_foreign_key_list(?)", (table,)))
    properties = connection.execute(
        "SELECT wr, strict FROM pragma_table_list WHERE schema = 'main' AND name = ?", (table,)
    ).fetchone()
    indexes = set()
    for _, name, unique, origin, partial in connection.execute(
        "SELECT * FROM pragma_index_list(?)", (table,)
    ):
        keys = tuple(connection.execute("SELECT * FROM pragma_index_xinfo(?)", (name,)))
        indexes.add((unique, origin, partial, keys))
    return columns, foreign_keys, properties, indexes


def _database_schema(connection: sqlite3.Connection, tables: set[str]) -> None:
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise WorkspaceBackupError("A workspace database failed SQLite integrity checks.")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise WorkspaceBackupError("A workspace database has an unbound relationship.")
    objects = set(
        connection.execute(
            "SELECT type, name FROM sqlite_schema WHERE name NOT GLOB 'sqlite_autoindex_*'"
        )
    )
    if objects != {("table", table) for table in tables}:
        raise WorkspaceBackupError("A workspace database contains unexpected schema objects.")
    with closing(sqlite3.connect(":memory:")) as expected:
        for name in sorted(tables):
            expected.execute(_TABLES[name])
        for name in tables:
            if _table_signature(connection, name) != _table_signature(expected, name):
                raise WorkspaceBackupError(
                    "A workspace database has incompatible table or key definitions."
                )


def _has_desk_recovery(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='filing_desk_recovery'"
        ).fetchone()
        is not None
    )


def _check_database(path: Path, *, archive_kind: ArchiveKind) -> set[str]:
    with path.open("rb") as stream:
        header = stream.read(20)
    if header[:16] != b"SQLite format 3\0" or header[18:20] != b"\x01\x01":
        raise WorkspaceBackupError("Workspace database snapshots must be standalone SQLite files.")
    with closing(_readonly(path, immutable=True)) as connection:
        if path.name == "reviews.sqlite":
            tables = {"thesis_versions"}
            if connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='thesis_approvals'"
            ).fetchone():
                tables.add("thesis_approvals")
            _database_schema(connection, tables)
            verify_review_backup(path)
        elif path.name == "watchlist.sqlite":
            _database_schema(connection, {"watchlist"})
            seen: set[str] = set()
            for (ticker,) in connection.execute("SELECT ticker FROM watchlist"):
                if normalize_ticker(ticker) != ticker or ticker in seen:
                    raise WorkspaceBackupError("The workspace watchlist has invalid tickers.")
                seen.add(ticker)
        elif path.name == "paper-runs.sqlite":
            _database_schema(connection, {"saved_paper_runs"})
            for row in connection.execute(
                "SELECT run_id, operation_id, created_at, receipt_json, receipt_hash "
                "FROM saved_paper_runs"
            ):
                _decode(row)
        else:
            tables = {"filing_desk_receipts", "filing_desk_operations"}
            if _has_desk_recovery(connection):
                tables.add("filing_desk_recovery")
            _database_schema(connection, tables)
            return _check_desk_rows(
                connection, path.parent, path.parent.parent / "archive", archive_kind
            )
    return set()


def _check_desk_rows(
    connection: sqlite3.Connection, state: Path, archive: Path, archive_kind: ArchiveKind
) -> set[str]:
    verified: dict[str, str] = {}
    published_bindings: dict[str, set[str]] = {}
    for key, evidence, receipt_json in connection.execute(
        "SELECT receipt_hash, evidence_json, receipt_json FROM filing_desk_receipts"
    ):
        packet, original_ids = decode_published_evidence(evidence)
        receipt = DeskReceipt.model_validate_json(receipt_json)
        if key in verified or key != receipt.receipt_hash:
            raise WorkspaceBackupError("A filing desk receipt does not match its index.")
        verify_desk_receipt(receipt, packet)
        verified[key] = canonical_sha256(packet)
        if original_ids:
            published_bindings[key] = set(original_ids)
    operations: set[str] = set()
    for operation, command_hash, receipt_hash in connection.execute(
        "SELECT operation_id, command_hash, receipt_hash FROM filing_desk_operations"
    ):
        if (
            not isinstance(operation, str)
            or _OPERATION_ID.fullmatch(operation) is None
            or operation in operations
            or not isinstance(command_hash, str)
            or _HEX.fullmatch(command_hash) is None
            or (receipt_hash is not None and receipt_hash not in verified)
        ):
            raise WorkspaceBackupError("A filing desk operation has an invalid receipt binding.")
        operations.add(operation)
    paths: set[str] = set()
    indexed_bindings: dict[str, set[str]] = {}
    if _has_desk_recovery(connection):
        for recovery in iter_filing_desk_recoveries(connection):
            if recovery.packet.dataset_kind != archive_kind or recovery.journal_path in paths:
                raise WorkspaceBackupError("A filing desk recovery has an invalid archive binding.")
            try:
                recovery.verify_archive(archive)
            except (PITArchiveError, OSError, ValueError) as exc:
                raise WorkspaceBackupError(
                    "A filing desk source tool receipt failed verification."
                ) from exc
            try:
                final = DeskCheckpoint.inspect(
                    state / recovery.journal_path, recovery.packet, association=recovery.association
                )
            except (DeskCheckpointError, OSError) as exc:
                raise WorkspaceBackupError(
                    "A required filing desk journal is missing or invalid."
                ) from exc
            indexed = recovery.receipt_hash
            if indexed is not None and (
                final is None
                or final.receipt_hash != indexed
                or verified.get(indexed) != recovery.packet_hash
            ):
                raise WorkspaceBackupError(
                    "The filing desk journal does not match its indexed receipt."
                )
            if indexed is not None and recovery.source_tool_receipt is not None:
                indexed_bindings.setdefault(indexed, set()).add(recovery.operation_id)
            paths.add(recovery.journal_path)
    if published_bindings != indexed_bindings:
        raise WorkspaceBackupError("Published filing source operations do not match their index.")
    return paths


def _verify_staged(stage: Path, manifest: _Manifest) -> None:
    paths = {item.path for item in manifest.files}
    with _open_root(stage) as root:
        _inventory(root, paths)
    journals: set[str] = set()
    for entry in manifest.files:
        if _fingerprint(stage, entry.path) != entry:
            raise WorkspaceBackupError(
                "Workspace file size or SHA-256 does not match its manifest."
            )
        if entry.path in {f"state/{name}" for name in _STATE}:
            journals.update(
                f"state/{path}"
                for path in _check_database(stage / entry.path, archive_kind=manifest.archive_kind)
            )
    if journals != {path for path in paths if _JOURNAL.fullmatch(path) is not None}:
        raise WorkspaceBackupError("The journal payload does not match its indexed operations.")
    archived = {path.removeprefix("archive/") for path in paths if path.startswith("archive/")}
    if archived != _archive_files(stage / "archive"):
        raise WorkspaceBackupError("The filing archive payload does not match its indexed sources.")


def _stage_bundle(
    source: int, stage: Path, expected_sha256: str | None
) -> tuple[_Manifest, WorkspaceBackupReceipt]:
    manifest, receipt = _load_manifest(source, expected_sha256)
    for name in _ROOTS:
        _mkdir(stage, stage / name)
    for entry in manifest.files:
        _copy_file(source, entry.path, stage, entry.size)
    _write_manifest(stage, manifest)
    _verify_staged(stage, manifest)
    return manifest, receipt


def verify_workspace(bundle: Path, *, expected_sha256: str | None = None) -> WorkspaceBackupReceipt:
    """Check manifest, inventory and semantic bindings on a private copy of the bundle."""
    with _open_root(bundle) as source, TemporaryDirectory(prefix=".workspace-verify-") as directory:
        _, receipt = _stage_bundle(source, Path(directory), expected_sha256)
        return receipt


def _destination(path: Path) -> Path:
    parent = path.parent.resolve(strict=True)
    _directory(parent)
    target = parent / path.name
    if _kind(target) is not None:
        raise WorkspaceBackupError("Workspace destination must be a fresh path.")
    return target


def _sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _publish(stage: Path, destination: Path, manifest: _Manifest) -> None:
    paths = {item.path for item in manifest.files}
    for relative in paths | {"manifest.json"}:
        with (stage / relative).open("rb") as stream:
            os.fsync(stream.fileno())
    for name in sorted(
        _expected_directories(paths), key=lambda item: item.count("/"), reverse=True
    ):
        _sync_directory(stage / name)
    _sync_directory(stage)
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise WorkspaceBackupError("The filesystem lacks no-replace workspace publication.")
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    # Linux AT_FDCWD and RENAME_NOREPLACE make publication atomic without clobbering a race winner.
    if rename(-100, os.fsencode(stage), -100, os.fsencode(destination), 1) != 0:
        code = ctypes.get_errno()
        if code in {errno.EEXIST, errno.ENOTEMPTY}:
            raise WorkspaceBackupError("Workspace destination already exists.")
        raise WorkspaceBackupError(
            "The filesystem could not publish a no-replace workspace snapshot."
        )
    _sync_directory(destination.parent)


def backup_workspace(
    state: Path,
    archive: Path,
    destination: Path,
    *,
    archive_kind: ArchiveKind,
    quiesced: bool,
) -> WorkspaceBackupReceipt:
    """Snapshot one workspace while its terminal and archive writers remain stopped."""
    if not quiesced:
        raise WorkspaceBackupError("Stop workspace and archive writers before backing up.")
    _directory(state)
    _directory(archive)
    target = _destination(destination)
    if any(target.is_relative_to(root.resolve()) for root in (state, archive)):
        raise WorkspaceBackupError("Workspace backup destination must be outside its source roots.")
    with TemporaryDirectory(prefix=".workspace-backup-", dir=target.parent) as directory:
        stage = Path(directory)
        for name in _ROOTS:
            _mkdir(stage, stage / name)
        budget = _Budget()
        paths = set()
        for name in _STATE:
            source = state / name
            if _kind(source) is not None:
                _regular(source)
                relative = f"state/{name}"
                _snapshot_database(source, stage / relative, budget)
                paths.add(relative)
        if "state/filing-desk.sqlite" in paths:
            paths.update(_copy_desk_journals(state, stage / "state", budget))
        with _open_root(archive) as source_root:
            paths.update(
                f"archive/{path}" for path in _copy_archive(source_root, stage / "archive", budget)
            )
        manifest = _Manifest(
            schema_version=_SCHEMA,
            archive_kind=archive_kind,
            absent=sorted(_OPTIONAL - paths),
            files=[_fingerprint(stage, name) for name in sorted(paths)],
        )
        _write_manifest(stage, manifest)
        _verify_staged(stage, manifest)
        _publish(stage, target, manifest)
        return WorkspaceBackupReceipt(
            _SCHEMA,
            sha256(_manifest_bytes(manifest)).hexdigest(),
            len(paths),
            sum(item.size for item in manifest.files),
        )


def _copy_desk_journals(state: Path, staged_state: Path, budget: _Budget) -> set[str]:
    paths: set[str] = set()
    with closing(_readonly(staged_state / "filing-desk.sqlite", immutable=True)) as connection:
        has_recovery = _has_desk_recovery(connection)
        with _open_root(state) as source:
            unreserved = tuple(
                unreserved_filing_desk_journals(connection, has_recovery_table=has_recovery)
            )
            if unreserved:
                _check_unreserved_journals(source, unreserved)
            if not has_recovery:
                return paths
            for recovery in iter_filing_desk_recoveries(connection):
                relative = recovery.journal_path
                try:
                    size = _size(source, relative)
                    budget.reserve(size)
                    _copy_file(source, relative, staged_state, size, journal=True)
                except OSError as exc:
                    raise WorkspaceBackupError(
                        "A required filing desk journal is missing or invalid."
                    ) from exc
                paths.add(f"state/{relative}")
    return paths


def _check_unreserved_journals(source: int, paths: tuple[str, ...]) -> None:
    try:
        with _open_directory(source, FILING_DESK_JOURNAL_DIRECTORY) as directory:
            for path in paths:
                try:
                    os.stat(Path(path).name, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                raise WorkspaceBackupError("A published filing review has an unindexed journal.")
    except FileNotFoundError:
        return


def _write_manifest(stage: Path, manifest: _Manifest) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    with os.fdopen(os.open(stage / "manifest.json", flags, 0o600), "wb") as stream:
        stream.write(_manifest_bytes(manifest))


def restore_workspace(
    bundle: Path, destination: Path, *, expected_sha256: str | None = None
) -> WorkspaceBackupReceipt:
    """Validate a private copy and publish it at a previously unused destination."""
    target = _destination(destination)
    if target.is_relative_to(bundle.resolve()):
        raise WorkspaceBackupError("Workspace restore destination must be outside its bundle.")
    with (
        _open_root(bundle) as source,
        TemporaryDirectory(prefix=".workspace-restore-", dir=target.parent) as directory,
    ):
        stage = Path(directory)
        manifest, receipt = _stage_bundle(source, stage, expected_sha256)
        _publish(stage, target, manifest)
        return receipt
