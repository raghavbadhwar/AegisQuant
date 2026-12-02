from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from multiprocessing import get_context
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import pytest

from aegis.pit_data import archive
from aegis.pit_data.archive import PITArchiveError, append_artifacts, read_artifact_ledger
from aegis.pit_data.models import PITArtifact

CAPTURED = datetime(2025, 8, 2, tzinfo=UTC)


def _artifact(accession: str, *, digest: str = "a" * 64, form: str = "10-Q") -> PITArtifact:
    return PITArtifact(
        artifact_id=f"sec:0000000001:{accession}",
        source="SEC_EDGAR",
        source_record_id=accession,
        entity_id="DEMO",
        artifact_type="filing",
        form=form,
        accession=accession,
        available_at=CAPTURED,
        ingested_at=CAPTURED,
        raw_path=f"raw/{digest[:2]}/{digest}.html",
        sha256=digest,
        parser_version="sec-pit-v1",
    )


def test_equal_retries_coalesce_and_amendment_remains_separate(tmp_path: Path) -> None:
    path = tmp_path / "artifact_ledger.jsonl"
    primary = _artifact("0000000001-25-000001")
    retry = primary.model_copy(update={"ingested_at": CAPTURED + timedelta(days=1)})
    amendment = _artifact("0000000001-25-000002", digest="b" * 64, form="10-Q/A")
    assert append_artifacts(path, (primary, retry, amendment)) == (primary, amendment)
    captured = path.read_bytes()
    assert append_artifacts(path, (retry, amendment)) == (primary, amendment)
    assert path.read_bytes() == captured
    assert read_artifact_ledger(path) == (primary, amendment)


def test_competing_writers_keep_every_distinct_artifact(tmp_path: Path) -> None:
    path = tmp_path / "artifact_ledger.jsonl"
    duplicate = _artifact("0000000001-25-000001")
    second = _artifact("0000000001-25-000002")
    third = _artifact("0000000001-25-000003")
    barrier = Barrier(2)

    def append(row: PITArtifact) -> None:
        barrier.wait(timeout=5)
        append_artifacts(path, (duplicate, row))

    with ThreadPoolExecutor(2) as pool:
        first_writer = pool.submit(append, second)
        second_writer = pool.submit(append, third)
        first_writer.result(timeout=5)
        second_writer.result(timeout=5)
    assert {row.artifact_id for row in read_artifact_ledger(path)} == {
        duplicate.artifact_id,
        second.artifact_id,
        third.artifact_id,
    }
    assert len(path.read_text().splitlines()) == 3


def test_conflict_and_malformed_history_preserve_original_index(tmp_path: Path) -> None:
    path = tmp_path / "artifact_ledger.jsonl"
    original = _artifact("0000000001-25-000001")
    replacement = _artifact("0000000001-25-000001", digest="b" * 64)
    other = _artifact("0000000001-25-000002")
    append_artifacts(path, (original,))
    captured = path.read_bytes()
    with pytest.raises(PITArchiveError, match="conflicting immutable artifact"):
        append_artifacts(path, (other, replacement))
    assert path.read_bytes() == captured

    unparseable = captured + b'{"artifact_id":'
    path.write_bytes(unparseable)
    with pytest.raises(PITArchiveError, match="artifact ledger line 2"):
        append_artifacts(path, (other,))
    assert path.read_bytes() == unparseable


def _terminate_before_publication(path: Path, row: PITArtifact) -> None:
    import os

    with patch.object(archive.os, "replace", side_effect=lambda *_: os._exit(42)):
        append_artifacts(path, (row,))


def test_unpublished_index_does_not_replace_prior_state(tmp_path: Path) -> None:
    path = tmp_path / "artifact_ledger.jsonl"
    original = _artifact("0000000001-25-000001")
    pending = _artifact("0000000001-25-000002")
    append_artifacts(path, (original,))
    captured = path.read_bytes()
    writer = get_context("fork").Process(target=_terminate_before_publication, args=(path, pending))
    writer.start()
    try:
        writer.join(timeout=5)
        assert writer.exitcode == 42
    finally:
        if writer.is_alive():
            writer.terminate()
            writer.join(timeout=5)
    assert path.read_bytes() == captured
    append_artifacts(path, (pending,))
    assert read_artifact_ledger(path) == (original, pending)
