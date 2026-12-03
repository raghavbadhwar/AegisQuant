"""Check disjoint issuer, accession and reporting-window metadata offline."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import NoReturn

_MAX_BYTES = 1024 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}")
_CIK = re.compile(r"[0-9]{1,10}")
_ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_FIELDS = frozenset({"issuer_cik", "accession", "period_start", "period_end"})
_INVALID = "Invalid cohort intake input."


class _IntakeParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # ArgumentParser diagnostics can print supplied values and private paths.
        raise ValueError(_INVALID)


@dataclass(frozen=True)
class _Window:
    issuer_cik: str
    accession: str
    period_start: date
    period_end: date


@dataclass
class _Cohort:
    windows: list[_Window]
    issuer_by_accession: dict[str, str]


def _read_pinned(path: Path, digest: str) -> bytes:
    if not path.is_file():
        raise ValueError
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES or sha256(raw).hexdigest() != digest:
        raise ValueError
    return raw


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    row: dict[str, object] = {}
    for key, value in pairs:
        if key in row:
            raise ValueError
        row[key] = value
    return row


def _parse_cohort(raw: bytes) -> _Cohort:
    rows = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_members)
    if not isinstance(rows, list) or not rows:
        raise ValueError

    windows: list[_Window] = []
    seen: set[_Window] = set()
    issuer_by_accession: dict[str, str] = {}
    for row in rows:
        if (
            not isinstance(row, dict)
            or row.keys() != _FIELDS
            or any(not isinstance(value, str) for value in row.values())
        ):
            raise ValueError
        issuer, accession = row["issuer_cik"], row["accession"]
        start, end = row["period_start"], row["period_end"]
        if (
            not _CIK.fullmatch(issuer)
            or not _ACCESSION.fullmatch(accession)
            or not _DATE.fullmatch(start)
            or not _DATE.fullmatch(end)
        ):
            raise ValueError
        normalized = issuer.lstrip("0")
        window = _Window(normalized, accession, date.fromisoformat(start), date.fromisoformat(end))
        if (
            not normalized
            or window.period_start > window.period_end
            or window in seen
            or issuer_by_accession.setdefault(accession, normalized) != normalized
        ):
            raise ValueError
        seen.add(window)
        windows.append(window)
    return _Cohort(windows, issuer_by_accession)


def _count_window_overlaps(development: list[_Window], candidate: list[_Window]) -> int:
    ordered_development = iter(sorted(development, key=lambda window: window.period_start))
    pending = next(ordered_development, None)
    furthest_end: date | None = None
    overlaps = 0
    # As candidate end dates advance, consider development windows that start by
    # that end. Only the latest end of that prefix is needed to detect intersection.
    for window in sorted(candidate, key=lambda window: window.period_end):
        while pending is not None and pending.period_start <= window.period_end:
            if furthest_end is None or pending.period_end > furthest_end:
                furthest_end = pending.period_end
            pending = next(ordered_development, None)
        if furthest_end is not None and furthest_end >= window.period_start:
            overlaps += 1
    return overlaps


def main(argv: Sequence[str] | None = None) -> int:
    parser = _IntakeParser(
        prog="aegis.harness.desk_cohort_intake", allow_abbrev=False, description=__doc__
    )
    for side in ("development", "candidate"):
        parser.add_argument(
            f"--{side}", type=Path, required=True, metavar="FILE", help=f"{side} metadata JSON"
        )
        parser.add_argument(
            f"--{side}-sha256",
            required=True,
            metavar="DIGEST",
            help=f"pinned SHA-256 of {side} bytes",
        )
    try:
        args = parser.parse_args(argv)
        if not _DIGEST.fullmatch(args.development_sha256) or not _DIGEST.fullmatch(
            args.candidate_sha256
        ):
            raise ValueError
        development_bytes = _read_pinned(args.development, args.development_sha256)
        candidate_bytes = _read_pinned(args.candidate, args.candidate_sha256)
        development = _parse_cohort(development_bytes)
        candidate = _parse_cohort(candidate_bytes)
    except (OSError, RecursionError, ValueError):
        print(_INVALID, file=sys.stderr)
        return 2

    shared_issuers = len(
        set(development.issuer_by_accession.values()).intersection(
            candidate.issuer_by_accession.values()
        )
    )
    shared_accessions = len(
        development.issuer_by_accession.keys() & candidate.issuer_by_accession.keys()
    )
    overlapping_windows = _count_window_overlaps(development.windows, candidate.windows)
    overlap = bool(shared_issuers or shared_accessions or overlapping_windows)
    report = {
        "development_sha256": args.development_sha256,
        "candidate_sha256": args.candidate_sha256,
        "development_windows": len(development.windows),
        "candidate_windows": len(candidate.windows),
        "shared_issuers": shared_issuers,
        "shared_accessions": shared_accessions,
        "candidate_windows_overlapping_development": overlapping_windows,
        "status": "overlap" if overlap else "eligible",
    }
    print(json.dumps(report, separators=(",", ":"), sort_keys=True))
    return int(overlap)


if __name__ == "__main__":
    sys.exit(main())
