"""Shared frozen graph replay for CLI and local research reporting."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from aegis.brokers import SimBroker
from aegis.data import FixtureDataClient
from aegis.fund.ledger import CycleRecord, SQLiteRunLedger
from aegis.fund.models import FixtureForecastProvider, ForecastProvider, load_replay_manifest
from aegis.fund.run_cycle import run_cycle
from aegis.fund.spec import load_fund_spec
from aegis.harness.agent_loader import load_agent_tree
from aegis.harness.graph import LangGraphForecastProvider
from aegis.harness.model_router import ReplayModelProvider
from aegis.harness.skill_loader import load_skill_tree


def run_frozen_replay(
    root: Path, case_path: Path, ledger: Path, desk: Literal["graph", "fixture"] = "graph"
) -> CycleRecord:
    """Run the same sealed graph and reconciled ledger used by the CLI."""
    manifest = load_replay_manifest(case_path)
    case = manifest.research_case()
    fund = load_fund_spec((root / manifest.fund_path).resolve())
    data_client = FixtureDataClient(root / "data/fixtures")
    fixture_provider = FixtureForecastProvider(
        (root / manifest.forecast_fixture).resolve(), (root / manifest.evidence_fixture).resolve()
    )
    provider: ForecastProvider
    if desk == "graph":
        preflight = fixture_provider.research(
            case, data_client.latest_snapshot(case.tickers, case.as_of)
        )
        provider = LangGraphForecastProvider(
            ReplayModelProvider((root / manifest.agent_output_fixture).resolve(), case.case_id),
            load_skill_tree(root / "skills"),
            load_agent_tree(root / "aegis/agents"),
            preflight.evidence,
        )
    else:
        provider = fixture_provider
    return run_cycle(
        fund,
        case,
        SimBroker(float(fund.capital)),
        data_client,
        provider,
        SQLiteRunLedger(ledger),
    )
