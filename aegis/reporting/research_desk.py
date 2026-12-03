"""Terminal projection of a sealed research dossier and its evidence audit."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict

from aegis.contracts import AuditFinding, Claim, EvidenceRecord, NumericClaim, canonical_sha256
from aegis.fund.models import ResearchDossier


class _ReportModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ResearchSource(_ReportModel):
    evidence_id: str
    source_id: str
    source_url: str | None
    section: str | None
    page: int | None
    coordinates: str | None
    available_at: AwareDatetime
    content_hash: str


class AuditedDeskClaim(_ReportModel):
    claim: Claim
    supporting_evidence_ids: tuple[str, ...]
    contradicting_evidence_ids: tuple[str, ...]
    artifact_ids: tuple[str, ...]
    calculations: tuple[NumericClaim, ...]


class ResearchStage(_ReportModel):
    sequence: int
    role: str
    event_id: str
    status: str
    artifact_id: str | None
    artifact_hash: str | None
    actual_model: str | None
    prompt_versions: tuple[str, ...]
    skill_versions: tuple[str, ...]
    audited_claim_ids: tuple[str, ...]
    warning_count: int


class DeskForecast(_ReportModel):
    forecast_id: str
    ticker: str
    horizon_days: int
    status: Literal["audited", "abstained", "audit_unavailable"]
    abstain_reason: str | None
    forecast_claim_id: str | None
    synthesis_artifact_ids: tuple[str, ...]


class ResearchDeskReport(_ReportModel):
    schema_version: str = "research-desk-v1"
    case_id: str
    as_of: AwareDatetime
    dossier_hash: str
    claim_graph_hash: str | None
    audit_input_hash: str | None
    audit_status: Literal["approved", "unavailable"]
    findings: tuple[AuditFinding, ...]
    stages: tuple[ResearchStage, ...]
    forecasts: tuple[DeskForecast, ...]
    claims: tuple[AuditedDeskClaim, ...]
    sources: tuple[ResearchSource, ...]


def _source_view(record: EvidenceRecord) -> ResearchSource:
    url = None
    if record.source_url:
        try:
            parsed = urlsplit(record.source_url)
            if (
                parsed.scheme in {"https", "http"}
                and parsed.hostname
                and parsed.username is None
                and parsed.password is None
            ):
                url = record.source_url
        except ValueError:
            pass
    return ResearchSource(
        evidence_id=record.evidence_id,
        source_id=record.source_id,
        source_url=url,
        section=record.section,
        page=record.page,
        coordinates=record.coordinates,
        available_at=record.available_at,
        content_hash=record.content_hash,
    )


def build_research_desk_report(dossier: ResearchDossier) -> ResearchDeskReport:
    """Join published provenance, without model calls or new forecast decisions."""
    if dossier.content_hash != canonical_sha256(dossier.hash_payload()):
        raise ValueError("research dossier content hash mismatch")
    graph = dossier.claim_graph
    audit = dossier.evidence_audit if graph is not None else None
    artifact_by_id = {artifact.artifact_id: artifact for artifact in dossier.artifacts}
    if len(artifact_by_id) != len(dossier.artifacts):
        raise ValueError("research dossier has duplicate artifact IDs")

    evidence = {item.evidence_id: item for item in dossier.evidence.records}
    approved_evidence = set(audit.approved_evidence_ids) if audit else set()
    approved_claims = set(audit.approved_claim_ids) if audit else set()
    if not approved_evidence.issubset(evidence):
        raise ValueError("research audit cites evidence outside the dossier")

    support: dict[str, set[str]] = defaultdict(set)
    contradiction: dict[str, set[str]] = defaultdict(set)
    by_claim: dict[str, set[str]] = defaultdict(set)
    by_artifact: dict[str, set[str]] = defaultdict(set)
    by_forecast: dict[str, set[str]] = defaultdict(set)
    numeric: dict[str, list[NumericClaim]] = defaultdict(list)
    claims: list[AuditedDeskClaim] = []

    if graph is not None and audit is not None:
        if not audit.approved or not approved_claims.issubset(
            claim.claim_id for claim in graph.claims
        ):
            raise ValueError("research audit does not approve the recorded claims")
        for edge in graph.edges:
            if edge.source_kind == "evidence":
                if edge.target_id in approved_claims and edge.source_id not in approved_evidence:
                    raise ValueError("audited claim source was outside the approved evidence")
                relation = support if edge.relation == "SUPPORTS" else contradiction
                relation[edge.target_id].add(edge.source_id)
            elif edge.source_kind == "claim" and edge.target_kind == "artifact":
                target = artifact_by_id.get(edge.target_id)
                if target is None or edge.source_id not in target.claim_ids:
                    raise ValueError("audited claim points to a missing or inconsistent artifact")
                by_claim[edge.source_id].add(edge.target_id)
                if edge.source_id in approved_claims:
                    by_artifact[edge.target_id].add(edge.source_id)
            elif edge.source_kind == "artifact" and edge.target_kind == "forecast":
                if edge.source_id not in artifact_by_id:
                    raise ValueError("forecast points to a missing synthesis artifact")
                by_forecast[edge.target_id].add(edge.source_id)
        for calculation in graph.numeric_claims:
            numeric[calculation.claim_id].append(calculation)
        for claim in sorted(graph.claims, key=lambda item: item.claim_id):
            if claim.claim_id not in approved_claims:
                continue
            if not set(claim.evidence_ids).issubset(approved_evidence):
                raise ValueError("audited claim cites evidence outside the approved bundle")
            claims.append(
                AuditedDeskClaim(
                    claim=claim,
                    supporting_evidence_ids=tuple(sorted(support[claim.claim_id])),
                    contradicting_evidence_ids=tuple(sorted(contradiction[claim.claim_id])),
                    artifact_ids=tuple(sorted(by_claim[claim.claim_id])),
                    calculations=tuple(sorted(numeric[claim.claim_id], key=lambda item: item.name)),
                )
            )

    stages: list[ResearchStage] = []
    for event in sorted(dossier.graph_events, key=lambda item: (item.sequence, item.event_id)):
        artifact_ref = event.metadata.get("artifact_id")
        artifact = artifact_by_id.get(artifact_ref) if isinstance(artifact_ref, str) else None
        if artifact_ref is not None and (artifact is None or event.node != artifact.producer_agent):
            raise ValueError("research stage references a missing or inconsistent artifact")
        stages.append(
            ResearchStage(
                sequence=event.sequence,
                role=event.node,
                event_id=event.event_id,
                status=event.status,
                artifact_id=artifact.artifact_id if artifact else None,
                artifact_hash=artifact.content_hash if artifact else None,
                actual_model=artifact.actual_model if artifact else None,
                prompt_versions=tuple(artifact.prompt_versions) if artifact else (),
                skill_versions=tuple(artifact.skill_versions) if artifact else (),
                audited_claim_ids=(
                    tuple(sorted(by_artifact[artifact.artifact_id])) if artifact else ()
                ),
                warning_count=len(artifact.warnings) if artifact else 0,
            )
        )

    forecasts: list[DeskForecast] = []
    audited_forecasts = {
        item.claim.claim_id: item.claim
        for item in claims
        if item.claim.claim_type == "forecast" and item.claim.status == "verified"
    }
    for forecast in sorted(dossier.forecasts, key=lambda item: (item.ticker, item.forecast_id)):
        forecast_claim_id = f"{forecast.forecast_id}:claim"
        forecast_claim = audited_forecasts.get(forecast_claim_id)
        recorded_claim = (
            forecast_claim is not None
            and not forecast.abstained
            and forecast_claim.statement == forecast.thesis
            and set(forecast_claim.evidence_ids) == set(forecast.evidence_ids)
        )
        status: Literal["audited", "abstained", "audit_unavailable"] = "audit_unavailable"
        if forecast.abstained:
            status = "abstained"
        elif recorded_claim:
            status = "audited"
        forecasts.append(
            DeskForecast(
                forecast_id=forecast.forecast_id,
                ticker=forecast.ticker,
                horizon_days=forecast.horizon_days,
                status=status,
                abstain_reason=forecast.abstain_reason,
                forecast_claim_id=forecast_claim_id if recorded_claim else None,
                synthesis_artifact_ids=tuple(sorted(by_forecast[forecast.forecast_id])),
            )
        )
    return ResearchDeskReport(
        case_id=dossier.case_id,
        as_of=dossier.as_of,
        dossier_hash=dossier.content_hash,
        claim_graph_hash=graph.content_hash if graph else None,
        audit_input_hash=audit.audited_input_hash if audit else None,
        audit_status="approved" if audit else "unavailable",
        findings=tuple(audit.findings) if audit else (),
        stages=tuple(stages),
        forecasts=tuple(forecasts),
        claims=tuple(claims),
        sources=tuple(_source_view(evidence[source_id]) for source_id in sorted(approved_evidence)),
    )
