"""Point-in-time catalog for the local SEC filing archive."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict

from .archive import PITArchiveError, read_artifact_ledger


class ArchivedFiling(BaseModel):
    model_config = ConfigDict(frozen=True)

    artifact_id: str
    accession: str
    cik: str
    ticker: str
    form: str
    period_end: AwareDatetime | None
    filed_at: AwareDatetime
    accepted_at: AwareDatetime | None
    available_at: AwareDatetime


def list_archived_filings(
    root: str | Path, *, as_of: datetime, cik: str | None = None
) -> tuple[ArchivedFiling, ...]:
    """List eligible EDGAR captures newest first without reading or exposing raw files."""
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    if cik is not None:
        if re.fullmatch(r"[0-9]{1,10}", cik) is None:
            raise ValueError("CIK must contain one to ten digits")
        cik = cik.zfill(10)

    catalog: list[ArchivedFiling] = []
    seen: set[str] = set()
    path = Path(root).resolve() / "normalized" / "artifact_ledger.jsonl"
    for row in read_artifact_ledger(path):
        if row.source != "SEC_EDGAR" or row.artifact_type != "filing" or row.available_at > as_of:
            continue
        issuer = row.metadata.get("cik")
        accession = row.accession
        if (
            not isinstance(issuer, str)
            or re.fullmatch(r"[0-9]{10}", issuer) is None
            or accession is None
            or re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession) is None
            or row.security_id != f"sec:{issuer}"
            or row.artifact_id != f"sec:{issuer}:{accession}"
            or row.source_record_id != accession
            or not row.form
            or row.filed_at is None
        ):
            raise PITArchiveError("filing ledger record lacks a valid SEC issuer and accession")
        if cik is not None and issuer != cik:
            continue
        if accession in seen:
            raise PITArchiveError(f"filing accession is ambiguous in the archive: {accession}")
        seen.add(accession)
        catalog.append(
            ArchivedFiling(
                artifact_id=row.artifact_id,
                accession=accession,
                cik=issuer,
                ticker=row.entity_id,
                form=row.form,
                period_end=row.period_end,
                filed_at=row.filed_at,
                accepted_at=row.accepted_at,
                available_at=row.available_at,
            )
        )
    return tuple(
        sorted(catalog, key=lambda item: (item.available_at, item.accession), reverse=True)
    )
