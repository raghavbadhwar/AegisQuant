"""Durable append-only index for raw point-in-time artifacts on local POSIX filesystems."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import ValidationError

from aegis.contracts import canonical_json

from .models import PITArtifact


class PITArchiveError(RuntimeError):
    """An immutable artifact index could not be read or safely updated."""


def _record(
    rows: dict[str, PITArtifact], row: PITArtifact, *, legacy_acceptance: bool = False
) -> None:
    previous = rows.get(row.artifact_id)
    if previous is None:
        rows[row.artifact_id] = row
        return
    ignore = {"ingested_at"}
    # Existing date-only captures predate exact acceptance metadata. Retain the original.
    if legacy_acceptance and previous.accepted_at is None:
        ignore.add("accepted_at")
    if row.model_dump(exclude=ignore) != previous.model_dump(exclude=ignore):
        raise PITArchiveError(f"conflicting immutable artifact: {row.artifact_id}")


def read_artifact_ledger(path: Path) -> tuple[PITArtifact, ...]:
    """Read a consistent index file and retain the first capture of each artifact."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return ()
    except UnicodeError as exc:
        raise PITArchiveError(f"invalid artifact ledger encoding: {path}") from exc
    rows: dict[str, PITArtifact] = {}
    for number, line in enumerate(lines, 1):
        if not line:
            continue
        try:
            _record(rows, PITArtifact.model_validate_json(line))
        except ValidationError as exc:
            raise PITArchiveError(f"invalid artifact ledger line {number}: {path}") from exc
    return tuple(rows.values())


def append_artifacts(path: Path, rows: tuple[PITArtifact, ...]) -> tuple[PITArtifact, ...]:
    """Publish a complete index atomically while holding a stable, separate lock file."""
    if not rows:
        return ()
    requested: dict[str, PITArtifact] = {}
    for row in rows:
        _record(requested, row)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f"{path.name}.lock")
    with lock_path.open("a+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        existing = read_artifact_ledger(path)
        indexed = {row.artifact_id: row for row in existing}
        for row in requested.values():
            _record(indexed, row, legacy_acceptance=True)
        if len(indexed) > len(existing):
            temporary: Path | None = None
            try:
                with NamedTemporaryFile(
                    dir=path.parent, prefix=f".{path.name}.", delete=False
                ) as stream:
                    temporary = Path(stream.name)
                    for item in indexed.values():
                        stream.write((canonical_json(item) + "\n").encode("utf-8"))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
                directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        return tuple(indexed[identifier] for identifier in requested)
