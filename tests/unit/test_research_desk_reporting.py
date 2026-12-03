import json
from pathlib import Path

import pytest

from aegis.contracts import ResearchCase
from aegis.data import FixtureDataClient, MarketSnapshot
from aegis.fund.models import FixtureForecastProvider, ResearchDossier, load_replay_manifest
from aegis.harness.agent_loader import load_agent_tree
from aegis.harness.graph import LangGraphForecastProvider
from aegis.harness.model_router import ReplayModelProvider
from aegis.harness.skill_loader import load_skill_tree
from aegis.reporting.research_desk import build_research_desk_report

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "data/fixtures/agent_outputs.json"


def _fixture() -> tuple[ResearchCase, MarketSnapshot, ResearchDossier]:
    manifest = load_replay_manifest(ROOT / "data/fixtures/cases/nvda_earnings_case.json")
    case = manifest.research_case()
    snapshot = FixtureDataClient(ROOT / "data/fixtures").latest_snapshot(case.tickers, case.as_of)
    dossier = FixtureForecastProvider(
        ROOT / manifest.forecast_fixture, ROOT / manifest.evidence_fixture
    ).research(case, snapshot)
    return case, snapshot, dossier


def _run_desk(path: Path) -> ResearchDossier:
    case, snapshot, fixture = _fixture()
    return LangGraphForecastProvider(
        ReplayModelProvider(path, case.case_id),
        load_skill_tree(ROOT / "skills"),
        load_agent_tree(ROOT / "aegis/agents"),
        fixture.evidence,
    ).research(case, snapshot)


def test_report_joins_real_replay_committee_claims_to_sources_and_calculations() -> None:
    dossier = _run_desk(FIXTURE)
    report = build_research_desk_report(dossier)

    assert report.dossier_hash == dossier.content_hash
    assert report.audit_status == "approved"
    assert report == build_research_desk_report(_run_desk(FIXTURE))
    assert [event.sequence for event in report.stages] == list(range(10))
    assert all(event.prompt_versions and event.actual_model for event in report.stages)
    sources = {source.evidence_id for source in report.sources}
    claim_ids = {claim.claim.claim_id for claim in report.claims}
    assert all(set(claim.supporting_evidence_ids).issubset(sources) for claim in report.claims)
    assert any(row.calculations and row.calculations[0].calculation_id for row in report.claims)
    assert all(f.status == "audited" and f.forecast_claim_id in claim_ids for f in report.forecasts)
    assert all(f.synthesis_artifact_ids == (f"{dossier.case_id}:cio",) for f in report.forecasts)
    assert "raw_uri" not in report.model_dump_json()


def test_report_distinguishes_model_failure_from_an_unavailable_audit(tmp_path: Path) -> None:
    payload = json.loads(FIXTURE.read_text())
    del payload["roles"]["evidence-auditor"]
    fixture = tmp_path / "recorded.json"
    fixture.write_text(json.dumps(payload), encoding="utf-8")
    failed_report = build_research_desk_report(_run_desk(fixture))
    auditor = next(item for item in failed_report.stages if item.role == "evidence-auditor")
    assert auditor.status == "abstained"
    assert auditor.warning_count > 0
    assert all(f.status == "abstained" and f.abstain_reason for f in failed_report.forecasts)

    _, _, raw = _fixture()
    fallback = build_research_desk_report(raw)
    assert fallback.audit_status == "unavailable"
    assert fallback.claims == fallback.sources == ()
    assert all(f.status == "audit_unavailable" for f in fallback.forecasts)


def test_report_rejects_an_in_memory_modified_dossier() -> None:
    _, _, raw = _fixture()
    invalid = raw.model_copy(update={"content_hash": "0" * 64})
    with pytest.raises(ValueError, match="content hash mismatch"):
        build_research_desk_report(invalid)
