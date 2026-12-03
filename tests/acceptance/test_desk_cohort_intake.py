"""Exercise the offline filing cohort screen with manufactured intake metadata."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

_COMMAND = [sys.executable, "-m", "aegis.harness.desk_cohort_intake"]
_MAX_BYTES = 1024 * 1024
_PRIVATE = "custodian-private-marker-726"
_DEV_NAME = f"development-{_PRIVATE}.json"
_CANDIDATE_NAME = f"candidate-{_PRIVATE}.json"


def _digest(body: bytes) -> str:
    return sha256(body).hexdigest()


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _row(cik: str, accession: int, start: str, end: str) -> dict[str, str]:
    # Every synthetic accession intentionally has an unrelated leading identifier.
    return {
        "issuer_cik": cik,
        "accession": f"0000098641-24-{accession:06d}",
        "period_start": start,
        "period_end": end,
    }


_VALID_DEV = _row("7356281", 1, "2018-01-01", "2018-01-10")
_VALID_CANDIDATE = _row("1395715", 2, "2028-01-01", "2028-01-10")


def _call(
    tmp_path: Path,
    development: bytes | None,
    candidate: bytes | None,
    *,
    development_pin: str | None = None,
    candidate_pin: str | None = None,
) -> subprocess.CompletedProcess[str]:
    development_path = tmp_path / _DEV_NAME
    candidate_path = tmp_path / _CANDIDATE_NAME
    if development is not None:
        development_path.write_bytes(development)
    if candidate is not None:
        candidate_path.write_bytes(candidate)
    args = [
        "--development",
        str(development_path),
        "--development-sha256",
        development_pin if development_pin is not None else _digest(development or b""),
        "--candidate",
        str(candidate_path),
        "--candidate-sha256",
        candidate_pin if candidate_pin is not None else _digest(candidate or b""),
    ]
    return subprocess.run(
        [*_COMMAND, *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=12,
    )


def _assert_report(
    result: subprocess.CompletedProcess[str],
    development: bytes,
    candidate: bytes,
    *,
    status: str,
    development_windows: int,
    candidate_windows: int,
    shared_issuers: int,
    shared_accessions: int,
    overlapping_windows: int,
) -> None:
    expected = {
        "development_sha256": _digest(development),
        "candidate_sha256": _digest(candidate),
        "development_windows": development_windows,
        "candidate_windows": candidate_windows,
        "shared_issuers": shared_issuers,
        "shared_accessions": shared_accessions,
        "candidate_windows_overlapping_development": overlapping_windows,
        "status": status,
    }
    assert result.returncode == {"eligible": 0, "overlap": 1}[status], result.stderr
    assert result.stdout.encode() == _json(expected) + b"\n"
    assert result.stderr == ""


def _assert_invalid(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 2, result.stderr
    assert result.stdout == ""
    assert result.stderr.strip()
    assert "Traceback" not in result.stderr
    for private in (
        _PRIVATE,
        _VALID_DEV["issuer_cik"],
        _VALID_CANDIDATE["issuer_cik"],
        _VALID_DEV["accession"],
        _VALID_CANDIDATE["accession"],
        _VALID_DEV["period_start"],
        _VALID_CANDIDATE["period_end"],
    ):
        assert private not in result.stderr


def test_disjoint_rows_allow_multiwindow_accessions_and_pin_exact_noncanonical_bytes(
    tmp_path: Path,
) -> None:
    development = b" " + _json([_VALID_DEV | {"issuer_cik": "9"}]) + b"\r\n"
    same_accession_second_window = {
        **_VALID_CANDIDATE,
        "issuer_cik": "0001395715",
        "period_start": "2028-02-29",
        "period_end": "2028-02-29",
    }
    candidate = (
        json.dumps([same_accession_second_window, _VALID_CANDIDATE], indent=2) + "\n"
    ).encode()
    _assert_report(
        _call(tmp_path, development, candidate),
        development,
        candidate,
        status="eligible",
        development_windows=1,
        candidate_windows=2,
        shared_issuers=0,
        shared_accessions=0,
        overlapping_windows=0,
    )


@pytest.mark.parametrize("reverse_order", [False, True])
def test_closed_window_counts_are_by_candidate_row_and_independent_of_issuer(
    tmp_path: Path,
    reverse_order: bool,
) -> None:
    development_rows = [
        _row("7356281", 21, "2020-03-01", "2020-03-05"),
        _row("7656231", 22, "2020-02-03", "2020-02-10"),
        _row("7356281", 21, "2020-02-07", "2020-02-13"),
        _row("7356281", 23, "2020-02-21", "2020-02-21"),
    ]
    candidate_rows = [
        # These first two overlap development windows from different issuers.
        _row("9567653", 31, "2020-02-01", "2020-02-12"),
        _row("9567653", 31, "2020-03-05", "2020-03-05"),
        _row("9567653", 32, "2020-02-21", "2020-02-21"),
        # Exactly one day after the first merged range and before the next.
        _row("9567653", 33, "2020-02-14", "2020-02-20"),
        # A single candidate row intersects all four development rows.
        _row("7656232", 34, "2020-02-02", "2020-03-06"),
        _row("7656232", 35, "2020-03-06", "2020-03-06"),
    ]
    if reverse_order:
        development_rows.reverse()
        candidate_rows.reverse()
    development, candidate = _json(development_rows), _json(candidate_rows)
    _assert_report(
        _call(tmp_path, development, candidate),
        development,
        candidate,
        status="overlap",
        development_windows=4,
        candidate_windows=6,
        shared_issuers=0,
        shared_accessions=0,
        overlapping_windows=4,
    )


def test_shared_identities_count_once_without_implying_period_overlap(tmp_path: Path) -> None:
    development = _json(
        [
            _VALID_DEV,
            {**_VALID_DEV, "period_end": "2018-02-01"},
            _row("2345678910", 77, "2017-01-01", "2017-02-02"),
        ]
    )
    candidate = _json(
        [
            _row("0007356281", 1, "2021-01-01", "2021-02-02"),
            _row("7356281", 1, "2021-03-01", "2021-04-02"),
            # The same accession may identify a different CIK across these
            # files. The shared accession alone excludes it from intake.
            _row("4321987654", 77, "2021-01-01", "2021-01-01"),
        ]
    )
    _assert_report(
        _call(tmp_path, development, candidate),
        development,
        candidate,
        status="overlap",
        development_windows=3,
        candidate_windows=3,
        shared_issuers=1,
        shared_accessions=2,
        overlapping_windows=0,
    )


@pytest.mark.parametrize("side", ["development", "candidate"])
@pytest.mark.parametrize("bad_pin", ["uppercase", "nonhex", "short", "different-bytes"])
def test_each_pin_requires_lowercase_sha256_of_the_exact_body(
    tmp_path: Path,
    side: str,
    bad_pin: str,
) -> None:
    development, candidate = _json([_VALID_DEV]), _json([_VALID_CANDIDATE])
    body = development if side == "development" else candidate
    correct = _digest(body)
    pin = {
        "uppercase": correct.upper(),
        "nonhex": "z" * 64,
        "short": correct[:-1],
        "different-bytes": _digest(body + b"\n"),
    }[bad_pin]
    _assert_invalid(_call(tmp_path, development, candidate, **{f"{side}_pin": pin}))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("issuer_cik", 1395715),
        ("issuer_cik", "0000000000"),
        ("issuer_cik", "00001395715"),
        ("issuer_cik", "\N{FULLWIDTH DIGIT ONE}395715"),
        ("issuer_cik", " 1395715"),
        ("accession", "000009864124000002"),
        ("accession", "0000098641-24-00002"),
        ("accession", "000009864\N{FULLWIDTH DIGIT ONE}-24-000002"),
        ("accession", None),
        ("period_start", "2028-1-01"),
        ("period_start", "2028-01-01T00:00:00"),
        ("period_end", "2028-02-30"),
        ("period_end", "20280110"),
        ("period_end", "2027-12-31"),
        ("period_end", False),
    ],
)
def test_invalid_identifiers_or_windows_report_no_private_metadata(
    tmp_path: Path, field: str, value: object
) -> None:
    development, candidate = _json([_VALID_DEV]), _json([{**_VALID_CANDIDATE, field: value}])
    _assert_invalid(_call(tmp_path, development, candidate))


@pytest.mark.parametrize(
    "defect",
    [
        "empty-array",
        "object",
        "non-object-row",
        "extra-key",
        "missing-key",
        "duplicate-member",
        "duplicate-normalized-row",
        "issuer-assignment",
        "utf8",
        "missing-file",
    ],
)
def test_invalid_structures_fail_without_disclosing_rows_or_paths(
    tmp_path: Path, defect: str
) -> None:
    development = _json([_VALID_DEV])
    row = _VALID_CANDIDATE.copy()
    if defect == "empty-array":
        candidate = _json([])
    elif defect == "object":
        candidate = _json(row)
    elif defect == "non-object-row":
        candidate = _json([row, _PRIVATE])
    elif defect == "extra-key":
        candidate = _json([row | {"extra": _PRIVATE}])
    elif defect == "missing-key":
        del row["period_start"]
        candidate = _json([row])
    elif defect == "duplicate-member":
        duplicate = _json([row])
        candidate = duplicate[:-2] + b',"issuer_cik":"1395715"}]'
    elif defect == "duplicate-normalized-row":
        candidate = _json([row, row | {"issuer_cik": "0001395715"}])
    elif defect == "issuer-assignment":
        candidate = _json([row, row | {"issuer_cik": "1357924", "period_end": "2028-01-11"}])
    elif defect == "utf8":
        candidate = _json([row]) + bytes([255, 254])
    else:
        candidate = None
    _assert_invalid(_call(tmp_path, development, candidate))


def test_intra_file_issuer_assignments_are_checked_on_the_development_side(
    tmp_path: Path,
) -> None:
    development = _json([_VALID_DEV, _VALID_DEV | {"issuer_cik": "6543841238"}])
    _assert_invalid(_call(tmp_path, development, _json([_VALID_CANDIDATE])))


def test_exact_one_mib_limit_includes_nonsemantic_padding_on_either_side(tmp_path: Path) -> None:
    development, candidate = _json([_VALID_DEV]), _json([_VALID_CANDIDATE])
    exact_development, exact_candidate = (
        body.ljust(_MAX_BYTES, b" ") for body in (development, candidate)
    )
    _assert_report(
        _call(tmp_path, exact_development, exact_candidate),
        exact_development,
        exact_candidate,
        status="eligible",
        development_windows=1,
        candidate_windows=1,
        shared_issuers=0,
        shared_accessions=0,
        overlapping_windows=0,
    )
    _assert_invalid(_call(tmp_path, exact_development + b" ", candidate))
    _assert_invalid(_call(tmp_path, development, exact_candidate + b" "))


def test_many_disjoint_candidate_windows_near_the_size_limit(tmp_path: Path) -> None:
    origin = date(1950, 1, 1)
    # Development and candidate dates alternate, so neither batch can be
    # rejected by checking only its earliest or latest reporting date.
    row_count = 9100
    development_rows, candidate_rows = [], []
    for index in range(row_count):
        earlier = (origin + timedelta(days=index * 2)).isoformat()
        later = (origin + timedelta(days=index * 2 + 1)).isoformat()
        development_rows.append(_row("7356281", index + 1, earlier, earlier))
        candidate_rows.append(_row("1395715", index + 10000, later, later))
    development, candidate = _json(development_rows), _json(list(reversed(candidate_rows)))
    assert 0.98 * _MAX_BYTES < len(development) <= _MAX_BYTES
    assert 0.98 * _MAX_BYTES < len(candidate) <= _MAX_BYTES
    _assert_report(
        _call(tmp_path, development, candidate),
        development,
        candidate,
        status="eligible",
        development_windows=row_count,
        candidate_windows=row_count,
        shared_issuers=0,
        shared_accessions=0,
        overlapping_windows=0,
    )
