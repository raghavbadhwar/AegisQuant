"""Real-source SEC PIT builder; it only runs when invoked with a declared SEC identity."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from aegis.contracts import canonical_json
from aegis.sources.raw_store import RawStore

from .archive import PITArchiveError, append_artifacts, read_artifact_ledger
from .fundamentals import PITFundamentalFact, normalize_sec_facts
from .models import PITArtifact, SecurityMasterRecord
from .nport import NPortHolding, normalize_nport_holdings
from .sec import SecPITClient
from .sec_original import ORIGINAL_PRIMARY_VERSION, has_original_primary, retain_original_capture

# The initial automatic corpus is statements-first. Event/ownership forms
# require an archive-index resolver because some SEC rows do not expose a
# stable primary-document route; callers may opt in after that resolver exists.
DEFAULT_FORMS = frozenset({"10-K", "10-Q", "10-K/A", "10-Q/A"})


class PITBuildError(RuntimeError):
    pass


def bootstrap(root: str | Path) -> Path:
    """Create the local-only PIT lake layout; never downloads data."""
    path = Path(root).resolve()
    for name in ("raw/sec", "normalized", "snapshots"):
        (path / name).mkdir(parents=True, exist_ok=True)
    readme = path / "README.md"
    if not readme.exists():
        readme.write_text(
            "# AegisQuant PIT Data Lake\n\n"
            "Generated local artifacts are immutable. Synthetic data is prohibited "
            "as release or performance evidence.\n"
        )
    return path


def _append_original_artifacts(
    lake: Path, ledger: Path, built: tuple[PITArtifact, ...]
) -> tuple[PITArtifact, ...]:
    def reconcile() -> tuple[PITArtifact, ...]:
        first = {artifact.artifact_id: artifact for artifact in read_artifact_ledger(ledger)}
        additions = []
        for current in built:
            previous = first.get(current.artifact_id)
            if previous is not None:
                current = retain_original_capture(lake, previous, current)
            first[current.artifact_id] = current
            additions.append(current)
        return tuple(additions)

    requested = reconcile()
    try:
        return append_artifacts(ledger, requested)
    except PITArchiveError:
        # Another acquisition may have published the same immutable filing first.
        updated = reconcile()
        if updated == requested:
            raise
        return append_artifacts(ledger, updated)


def ingest_sec(
    root: str | Path,
    user_agent: str,
    tickers: tuple[str, ...],
    *,
    allowed_forms: frozenset[str] = DEFAULT_FORMS,
    filing_start: date | None = None,
    filing_end: date | None = None,
    original_primary: bool = False,
) -> tuple[PITArtifact, ...]:
    """Download official SEC filing evidence and append non-mutating ledger rows."""
    if filing_start is not None and filing_end is not None and filing_end < filing_start:
        raise PITBuildError("SEC filing end must not precede filing start")
    lake = bootstrap(root)
    ledger = lake / "normalized" / "artifact_ledger.jsonl"
    try:
        existing = {artifact.artifact_id: artifact for artifact in read_artifact_ledger(ledger)}
    except PITArchiveError as exc:
        raise PITBuildError(str(exc)) from exc
    client = SecPITClient(user_agent, RawStore(lake / "raw"))
    mappings = client.ticker_cik_map()
    requested = tuple(sorted({ticker.upper() for ticker in tickers}))
    missing = sorted(set(requested).difference(mappings))
    if missing:
        raise PITBuildError(f"SEC ticker/CIK mapping missing: {', '.join(missing)}")
    built: list[PITArtifact] = []
    normalized_facts: list[PITFundamentalFact] = []
    securities: list[SecurityMasterRecord] = []
    for ticker in requested:
        cik = mappings[ticker]
        filings = client.submissions(cik)
        securities.append(
            SecurityMasterRecord(
                canonical_security_id=f"sec:{cik}",
                ticker=ticker,
                cik=cik,
                issuer=ticker,
                valid_from=datetime.now(UTC),
                source="SEC_EDGAR",
                source_version="company-tickers",
            )
        )
        captured_accessions: dict[str, datetime] = {}
        for filing in filings:
            if (
                filing.form not in allowed_forms
                or (filing_start is not None and filing.filed_at.date() < filing_start)
                or (filing_end is not None and filing.filed_at.date() > filing_end)
            ):
                continue
            identifier = f"sec:{cik}:{filing.accession_number}"
            prior = existing.get(identifier)
            if prior is not None and has_original_primary(prior) != original_primary:
                raise PITBuildError(f"incompatible capture mode for immutable filing: {identifier}")
            metadata: dict[str, str | int] = {
                "primary_document": filing.primary_document,
                "cik": cik,
            }
            parser_version = "sec-pit-v1"
            if original_primary:
                try:
                    receipt, derivation = client.filing_original_primary(filing)
                except PITArchiveError as exc:
                    raise PITBuildError(str(exc)) from exc
                metadata.update(derivation)
                parser_version = ORIGINAL_PRIMARY_VERSION
            else:
                receipt = client.filing_document(filing)
            captured_accessions[filing.accession_number] = filing.available_at
            built.append(
                PITArtifact(
                    artifact_id=identifier,
                    source="SEC_EDGAR",
                    source_record_id=filing.accession_number,
                    entity_id=ticker,
                    security_id=f"sec:{cik}",
                    artifact_type="filing",
                    form=filing.form,
                    accession=filing.accession_number,
                    period_end=filing.period_end,
                    filed_at=filing.filed_at,
                    accepted_at=filing.accepted_at,
                    available_at=filing.available_at,
                    ingested_at=receipt.fetched_at,
                    raw_path=receipt.raw_uri,
                    sha256=receipt.content_hash,
                    parser_version=parser_version,
                    metadata=metadata,
                )
            )
        # Company Facts is a current cumulative API response.  Do not emit a
        # normalized value unless its accession was captured as an allowed
        # filing artifact in this run; otherwise the fact's claimed raw lineage
        # would point to an absent or disallowed document.
        sourced_facts = tuple(
            item.model_copy(
                update={
                    "available_at": max(
                        item.available_at, captured_accessions[item.accession_number]
                    )
                }
            )
            for item in client.company_facts(cik)
            if item.form in allowed_forms and item.accession_number in captured_accessions
        )
        normalized_facts.extend(normalize_sec_facts(ticker, sourced_facts))
    try:
        captured = (
            _append_original_artifacts(lake, ledger, tuple(built))
            if original_primary
            else append_artifacts(ledger, tuple(built))
        )
    except PITArchiveError as exc:
        raise PITBuildError(str(exc)) from exc
    facts_path = lake / "normalized" / "fundamental_fact_versions.jsonl"
    known_fact_versions = set(facts_path.read_text().splitlines()) if facts_path.exists() else set()
    new_fact_rows = [canonical_json(item) for item in normalized_facts]
    if new_fact_rows:
        facts_path.parent.mkdir(parents=True, exist_ok=True)
        with facts_path.open("a") as handle:
            handle.write(
                "".join(item + "\n" for item in new_fact_rows if item not in known_fact_versions)
            )
    security_path = lake / "normalized" / "security_master.jsonl"
    known_security_ids = (
        {
            SecurityMasterRecord.model_validate_json(row).canonical_security_id
            for row in security_path.read_text().splitlines()
            if row
        }
        if security_path.exists()
        else set()
    )
    security_additions = [
        canonical_json(item)
        for item in securities
        if item.canonical_security_id not in known_security_ids
    ]
    if security_additions:
        with security_path.open("a") as handle:
            handle.write("".join(item + "\n" for item in security_additions))
    return captured


def normalize_nport(
    root: str | Path,
    archive_path: str | Path,
    *,
    raw_artifact_id: str,
    series_ids: frozenset[str],
) -> tuple[NPortHolding, ...]:
    """Persist selected real N-PORT rows; source zip remains immutable in raw store."""
    lake = bootstrap(root)
    rows = normalize_nport_holdings(
        archive_path, raw_artifact_id=raw_artifact_id, series_ids=series_ids
    )
    output = lake / "normalized" / "nport_holdings.jsonl"
    existing = set(output.read_text().splitlines()) if output.exists() else set()
    additions = [canonical_json(item) for item in rows]
    if additions:
        with output.open("a") as handle:
            handle.write("".join(item + "\n" for item in additions if item not in existing))
    return rows
