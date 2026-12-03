"""Project a draft development register from eight published evidence files."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple, NotRequired, TypedDict
from urllib.parse import urlsplit

_EVIDENCE = "docs/factory/evidence"
_ORIGINAL_LEDGER = f"{_EVIDENCE}/original-sec-primary/artifact-ledger.jsonl"
_ANNUAL_LEDGER = f"{_EVIDENCE}/annual-filing-comparisons/annual-ledger.jsonl"
_FILING_MAP = f"{_EVIDENCE}/reviewer-scope-probe/filing-map.json"
_APPLE = f"{_EVIDENCE}/original-sec-primary/AAPL-cutoff.json"
_CATERPILLAR = f"{_EVIDENCE}/material-omission-audit/caterpillar-corrected-comparison.json"
_COCA_COLA = f"{_EVIDENCE}/annual-filing-comparisons/KO-cutoff.json"
_TESLA = f"{_EVIDENCE}/annual-filing-comparisons/TSLA-cutoff.json"
_SOLESENCE = f"{_EVIDENCE}/material-omission-audit/solesence-correction.json"
_LEDGERS = (_ORIGINAL_LEDGER, _ANNUAL_LEDGER)
_CELL_COMPARISONS = (_CATERPILLAR, _COCA_COLA, _TESLA, _SOLESENCE)
_SOURCES = (*_LEDGERS, _FILING_MAP, _APPLE, *_CELL_COMPARISONS)

_CIK = re.compile(r"[0-9]{1,10}")
_ACCESSION_PATTERN = r"[0-9]{10}-[0-9]{2}-[0-9]{6}"
_ACCESSION = re.compile(_ACCESSION_PATTERN)
_DATE_PATTERN = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_DATE = re.compile(_DATE_PATTERN)
_SEC_PATH = re.compile(r"/Archives/edgar/data/([0-9]{1,10})/([0-9]{18})/[^/]+")
_APPLE_ACCESSION = re.compile(rf"(?<!\S)Filing accession ({_ACCESSION_PATTERN})\.")
_APPLE_PERIOD = re.compile(
    rf" (?:from ({_DATE_PATTERN}) through ({_DATE_PATTERN})|at ({_DATE_PATTERN}))$"
)
_FORM = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*(?:/A)?")


class _Locator(TypedDict):
    source_path: str
    line: NotRequired[int]
    json_pointer: str


@dataclass(frozen=True)
class _Filing:
    issuer_cik: str
    form: str
    locators: list[_Locator] = field(default_factory=list)


class _Window(NamedTuple):
    issuer_cik: str
    accession: str
    period_start: str
    period_end: str


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object.")
    return value


def _array(value: object) -> list[object]:
    if not isinstance(value, list) or not value:
        raise ValueError("Expected a nonempty array.")
    return value


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty string.")
    return value


def _cik(value: object) -> str:
    text = _text(value)
    if not _CIK.fullmatch(text) or not (normalized := text.lstrip("0")):
        raise ValueError("Invalid SEC issuer CIK.")
    return normalized


def _accession(value: object) -> str:
    text = _text(value)
    if not _ACCESSION.fullmatch(text):
        raise ValueError("Invalid SEC accession.")
    return text


def _sec_source(value: object, accession: str) -> str:
    url = urlsplit(_text(value))
    path = _SEC_PATH.fullmatch(url.path)
    if (
        url.scheme != "https"
        or url.netloc not in ("sec.gov", "www.sec.gov")
        or path is None
        or path[2] != accession.replace("-", "")
    ):
        raise ValueError("SEC source URL does not match the accession.")
    return _cik(path[1])


def _check_artifact(value: object, issuer: str, accession: str) -> None:
    namespace, cik, artifact_accession = _text(value).split(":")
    if namespace != "sec" or _cik(cik) != issuer or artifact_accession != accession:
        raise ValueError("SEC artifact identity does not match the filing.")


def _pointer_part(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _period_date(value: object) -> str:
    text = _text(value)
    if not _DATE.fullmatch(text):
        raise ValueError("Invalid reporting date.")
    return date.fromisoformat(text).isoformat()


class _Register:
    def __init__(self) -> None:
        self.filings: dict[str, _Filing] = {}
        self.windows: dict[_Window, list[_Locator]] = {}

    def filing(self, issuer: str, accession: str, form: object, locator: _Locator) -> None:
        form = _text(form)
        if not _FORM.fullmatch(form):
            raise ValueError("Invalid SEC filing form.")
        filing = self.filings.setdefault(accession, _Filing(issuer, form))
        if (filing.issuer_cik, filing.form) != (issuer, form):
            raise ValueError("Conflicting issuer CIK or form for one SEC accession.")
        filing.locators.append(locator)

    def window(
        self,
        issuer: str,
        accession: str,
        start: object,
        end: object,
        locator: _Locator,
        form: object = None,
    ) -> None:
        filing = self.filings.get(accession)
        if (
            filing is None
            or filing.issuer_cik != issuer
            or (form is not None and filing.form != form)
        ):
            raise ValueError("A reporting window does not match a registered SEC filing.")
        period_end = _period_date(end)
        period_start = period_end if start is None else _period_date(start)
        if period_start > period_end:
            raise ValueError("A reporting window ends before it starts.")
        window = _Window(issuer, accession, period_start, period_end)
        self.windows.setdefault(window, []).append(locator)
        filing.locators.append(locator)


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    members: dict[str, object] = {}
    for key, value in pairs:
        if key in members:
            raise ValueError("Duplicate JSON member.")
        members[key] = value
    return members


def _load_sources(root: Path) -> tuple[dict[str, object], dict[str, str]]:
    contents: dict[str, object] = {}
    hashes: dict[str, str] = {}
    for path in _SOURCES:
        try:
            raw = (root / path).read_bytes()
        except OSError:
            raise ValueError(f"Missing or unreadable source {path}.") from None
        hashes[path] = sha256(raw).hexdigest()
        try:
            text = raw.decode("utf-8")
            if path in _LEDGERS:
                contents[path] = [
                    json.loads(line, object_pairs_hook=_unique_members)
                    for line in text.removesuffix("\n").split("\n")
                ]
            else:
                contents[path] = json.loads(text, object_pairs_hook=_unique_members)
        except (RecursionError, ValueError):
            raise ValueError(f"Invalid JSON in source {path}.") from None
    return contents, hashes


def _ledger(register: _Register, source: str, payload: object) -> None:
    for line, value in enumerate(_array(payload), start=1):
        row = _object(value)
        issuer = _cik(_object(row["metadata"])["cik"])
        accession = _accession(row["accession"])
        if "artifact_id" in row:
            _check_artifact(row["artifact_id"], issuer, accession)
        if "source_record_id" in row and row["source_record_id"] != accession:
            raise ValueError("A source ledger references a different accession.")
        register.filing(
            issuer,
            accession,
            row["form"],
            {"source_path": source, "line": line, "json_pointer": ""},
        )


def _filing_map(register: _Register, payload: object) -> None:
    data = _object(payload)
    sources = _object(data["sources"])
    if not sources:
        raise ValueError("The filing map has no published sources.")
    accessions: dict[str, str] = {}
    for key, value in sources.items():
        row = _object(value)
        accession = _accession(row["accession"])
        issuer = _sec_source(row["primary_document"], accession)
        if "header" in row and _sec_source(row["header"], accession) != issuer:
            raise ValueError("A filing map header names a different issuer.")
        register.filing(
            issuer,
            accession,
            row["form"],
            {"source_path": _FILING_MAP, "json_pointer": f"/sources/{_pointer_part(key)}"},
        )
        accessions[key] = accession
    if "bindings" in data:
        for value in _object(data["bindings"]).values():
            binding = _object(value)
            if accessions.get(_text(binding["source"])) != _accession(binding["accession"]):
                raise ValueError("A filing map binding names a different accession.")


def _apple_excerpts(register: _Register, payload: object) -> None:
    observed: set[str] = set()
    for index, value in enumerate(_array(_object(payload)["evidence"])):
        row = _object(value)
        text = _text(row["text"])
        source = row["source_url"]
        if source is None and "Calculated from verified filing cells " in text:
            if "XBRL concept" in text or "Filing accession " in text:
                raise ValueError("A derived Apple excerpt contains conflicting filing metadata.")
            continue
        leading, marker, tail = text.partition(". XBRL concept ")
        period = _APPLE_PERIOD.search(leading)
        accessions = _APPLE_ACCESSION.findall(tail)
        if not marker or period is None or len(accessions) != 1:
            raise ValueError("An Apple source excerpt lacks its explicit period or accession.")
        accession = accessions[0]
        start, end, instant = period.groups()
        register.window(
            _sec_source(source, accession),
            accession,
            start,
            instant if instant is not None else end,
            {"source_path": _APPLE, "json_pointer": f"/evidence/{index}"},
        )
        observed.add(accession)
    if len(observed) != 2:
        raise ValueError("The Apple source excerpts do not cover two filing accessions.")
    if len({register.filings[accession].issuer_cik for accession in observed}) != 1:
        raise ValueError("The Apple source excerpts name different issuers.")


def _cell_comparison(register: _Register, source: str, payload: object) -> None:
    data = _object(payload)
    accessions = {_accession(data["previous_accession"]), _accession(data["current_accession"])}
    if len(accessions) != 2:
        raise ValueError("A filing comparison must name two accessions.")
    if source == _SOLESENCE:
        for side in ("previous", "current"):
            key = f"{side}_vintage"
            vintage = _object(data[key])
            accession = _accession(vintage["accession"])
            if accession != data[f"{side}_accession"]:
                raise ValueError("A correction vintage and its comparison accession disagree.")
            register.filing(
                _sec_source(vintage["source_url"], accession),
                accession,
                vintage["form"],
                {"source_path": source, "json_pointer": f"/{key}"},
            )

    observed: set[str] = set()
    for index, value in enumerate(_array(data["source_cells"])):
        cell = _object(value)
        accession = _accession(cell["accession"])
        issuer = _sec_source(cell["source_url"], accession)
        if "artifact_id" in cell:
            _check_artifact(cell["artifact_id"], issuer, accession)
        register.window(
            issuer,
            accession,
            cell["period_start"],
            cell["period_end"],
            {"source_path": source, "json_pointer": f"/source_cells/{index}"},
            cell.get("form"),
        )
        observed.add(accession)
    if observed != accessions:
        raise ValueError("Source cells disagree with the filing comparison accessions.")
    if len({register.filings[accession].issuer_cik for accession in observed}) != 1:
        raise ValueError("A filing comparison names different issuers.")


def _open_coverage(register: _Register) -> list[dict[str, object]]:
    known_gaps = (
        (
            ("0000018230-25-000040",),
            "Caterpillar H1 and standalone Q2 diagnostic needs complete current and prior windows.",
        ),
        (
            ("0001045810-25-000082", "0001045810-25-000116"),
            "NVIDIA H20 forecast and realized quarters need explicit complete reporting windows.",
        ),
        (
            ("0001104659-25-042659",),
            "Tesla amendment needs confirmation of affected reporting periods and source scope.",
        ),
    )
    if any(accession not in register.filings for ids, _ in known_gaps for accession in ids):
        raise ValueError("Missing an accession required by the published coverage notes.")
    coverage: list[dict[str, object]] = [
        {"accessions": list(ids), "gap": gap} for ids, gap in known_gaps
    ]
    coverage.append(
        {
            "accessions": [],
            "gap": (
                "The custodian still needs the complete development archive, complete operands, "
                "rights attestations and independent review before approval."
            ),
        }
    )
    return coverage


def _project(root: Path) -> dict[str, object]:
    sources, hashes = _load_sources(root)
    register = _Register()
    for path in _LEDGERS:
        _ledger(register, path, sources[path])
    _filing_map(register, sources[_FILING_MAP])
    _apple_excerpts(register, sources[_APPLE])
    for path in _CELL_COMPARISONS:
        _cell_comparison(register, path, sources[path])

    windows = sorted(register.windows, key=lambda window: (int(window.issuer_cik), *window[1:]))
    ordered_filings = sorted(
        register.filings.items(), key=lambda item: (int(item[1].issuer_cik), item[0])
    )
    return {
        "development_windows": [window._asdict() for window in windows],
        "development_accessions": {
            "status": "draft_unapproved",
            "source_sha256": hashes,
            "accessions": [
                {
                    "issuer_cik": filing.issuer_cik,
                    "accession": accession,
                    "form": filing.form,
                    "locators": filing.locators,
                }
                for accession, filing in ordered_filings
            ],
            "window_provenance": [
                {**window._asdict(), "locators": register.windows[window]} for window in windows
            ],
            "open_coverage": _open_coverage(register),
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source-root", type=Path, required=True, help="published checkout root")
    args = parser.parse_args(argv)
    try:
        result = _project(args.source_root)
    except KeyError:
        print("Development register error: a required evidence field is missing.", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"Development register error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
