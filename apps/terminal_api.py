"""Single-user, loopback-only research terminal for local point-in-time datasets."""

from __future__ import annotations

import csv
import io
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints
from starlette.middleware.base import RequestResponseEndpoint
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import Response

from aegis.contracts import CompanyResearchRequest, FundamentalResearchDossier
from aegis.contracts.execution import Fill
from aegis.data import FixtureDataClient
from aegis.fund.backtest import BacktestResult, backtest_fund
from aegis.fund.ledger import CycleRecord, SQLiteRunLedger
from aegis.fund.spec import load_fund_spec
from aegis.fundamentals.fixtures import FundamentalFixture
from aegis.fundamentals.graph import FixtureFundamentalProvider, run_fundamental_graph
from aegis.fundamentals.thesis import (
    ThesisApproval,
    ThesisApprovalConflict,
    ThesisLedger,
    ThesisLedgerError,
    compare_live_thesis_versions,
    read_thesis_reviews,
)
from aegis.harness.research_writer import DraftExplanation, explain_filing_comparison
from aegis.pit_data.archive import PITArchiveError
from aegis.pit_data.filing_catalog import ArchivedFiling, list_archived_filings
from aegis.pit_data.filing_restatement import FilingRestatement, compare_filing_restatement
from aegis.pit_data.filing_review import FilingComparison, compare_archived_filings
from aegis.quant_research.demo import (
    demo_event_study,
    demo_factor_diagnostics,
    demo_regime,
    demo_universe,
)
from aegis.quant_research.forecasting import ForecastEvaluationReceipt, evaluate_forecasts
from aegis.reporting.attribution import attribute_backtest
from aegis.reporting.fundamental_dossier import dossier_markdown
from aegis.reporting.research_desk import ResearchDeskReport, build_research_desk_report
from aegis.reporting.view_models import evidence_rows, graph_rows, portfolio_rows, run_summary
from aegis.research_lab.execution_costs import ExecutionCostStudy, execute_cost_study
from apps.forecast_evaluation import demo_forecast_spec
from apps.terminal_desk import create_desk_router
from apps.terminal_runs import (
    PaperRunCommand,
    PaperRunComparison,
    PaperRunConflict,
    PaperRunIntegrityError,
    PaperRunNotFound,
    PaperRunSpec,
    PaperRunSpecCommand,
    PaperRunSpecInput,
    PaperRunSummary,
    SavedBacktestStore,
    SavedPaperRun,
    plan_paper_run,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "data/fixtures"
DEMO_UNIVERSE = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL"]
LocalText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Accession = Annotated[str, StringConstraints(pattern=r"^\d{10}-\d{2}-\d{6}$")]


class ApprovalCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vintage: LocalText
    operation_id: LocalText
    reviewer: LocalText
    note: Annotated[str, StringConstraints(max_length=4000)] = ""


class ArchivedReview(BaseModel):
    comparison: FilingComparison
    explanation: DraftExplanation


class WorkspaceQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]


class PaperQuestionPlan(BaseModel):
    kind: Literal["backtest"] = "backtest"
    spec: PaperRunSpec


class DossierQuestionPlan(BaseModel):
    kind: Literal["dossier"] = "dossier"
    vintage: str
    ticker: str
    company: str
    as_of: AwareDatetime


class PaperRunPoint(BaseModel):
    decision_at: AwareDatetime
    marked_at: AwareDatetime
    portfolio_nav: float
    benchmark_nav: float
    cash: float
    drawdown: float
    benchmark_drawdown: float


class PaperRunFill(BaseModel):
    cycle_id: str
    decision_at: AwareDatetime
    fill: Fill


class PaperRunView(BaseModel):
    summary: PaperRunSummary
    series: tuple[PaperRunPoint, ...]
    fills: tuple[PaperRunFill, ...]
    benchmark: str
    code_revision: str
    code_tree_hash: str
    environment_lock_hash: str


@dataclass(frozen=True)
class Fixture:
    path: Path
    request: CompanyResearchRequest = field(compare=False, hash=False)


def _fixtures() -> dict[str, Fixture]:
    return {
        path.stem: Fixture(path, FundamentalFixture.model_validate_json(path.read_bytes()).request)
        for path in sorted((FIXTURES / "fundamentals").glob("*.json"))
    }


@lru_cache(maxsize=20)
def _dossier(fixture: Fixture) -> FundamentalResearchDossier:
    return run_fundamental_graph(fixture.request, FixtureFundamentalProvider(fixture.path))


@lru_cache(maxsize=1)
def _backtest() -> BacktestResult:
    with TemporaryDirectory(prefix="aegis-terminal-backtest-") as directory:
        return backtest_fund(
            load_fund_spec(ROOT / "configs/funds/demo-fund.yaml"),
            DEMO_UNIVERSE,
            date(2024, 1, 1),
            date(2024, 3, 31),
            FixtureDataClient(FIXTURES),
            SQLiteRunLedger(Path(directory) / "runs.sqlite"),
        )


def _approved_conflict(exc: ThesisLedgerError) -> HTTPException:
    return HTTPException(409, str(exc))


@lru_cache(maxsize=1)
def _fixture_cost_study() -> ExecutionCostStudy:
    with TemporaryDirectory(prefix="aegis-terminal-cost-study-") as directory:
        output = Path(directory)
        return execute_cost_study(
            load_fund_spec(ROOT / "configs/funds/demo-fund.yaml"),
            DEMO_UNIVERSE,
            date(2024, 1, 1),
            date(2024, 3, 31),
            FixtureDataClient(FIXTURES),
            base_ledger=SQLiteRunLedger(output / "base.sqlite"),
            stress_ledger=SQLiteRunLedger(output / "stress.sqlite"),
        )


@lru_cache(maxsize=1)
def _fixture_desk_report() -> ResearchDeskReport:
    with TemporaryDirectory(prefix="aegis-terminal-replay-") as directory:
        # The replay guard patches sockets process-wide. Keep it outside the HTTP worker.
        try:
            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "apps.cli",
                    "replay",
                    str(FIXTURES / "cases/nvda_earnings_case.json"),
                    "--ledger",
                    str(Path(directory) / "replay.sqlite"),
                ],
                cwd=ROOT,
                check=True,
                capture_output=True,
                timeout=45,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(503, "The sealed research replay could not finish.") from exc
        record = CycleRecord.model_validate_json(process.stdout)
        return build_research_desk_report(record.dossier)


def _paper_run_view(saved: SavedPaperRun) -> PaperRunView:
    result = saved.result
    first = result.records[0]
    peak = benchmark_peak = first.equity_before
    series = []
    for record, nav, benchmark in zip(
        result.records, result.nav, result.benchmark_nav, strict=True
    ):
        peak = max(peak, nav)
        benchmark_peak = max(benchmark_peak, benchmark)
        series.append(
            PaperRunPoint(
                decision_at=record.case.as_of,
                marked_at=(
                    record.opening_execution.mark_at
                    if record.opening_execution is not None
                    else record.case.created_at
                ),
                portfolio_nav=nav,
                benchmark_nav=benchmark,
                cash=record.cash_after,
                drawdown=(nav - peak) / peak,
                benchmark_drawdown=(benchmark - benchmark_peak) / benchmark_peak,
            )
        )
    return PaperRunView(
        summary=saved.summary,
        series=tuple(series),
        fills=tuple(
            PaperRunFill(cycle_id=record.run_id, decision_at=record.case.as_of, fill=fill)
            for record in result.records
            for fill in record.fills
        ),
        benchmark=first.fund.benchmark,
        code_revision=first.reproducibility.code_revision,
        code_tree_hash=first.reproducibility.code_tree_hash,
        environment_lock_hash=first.reproducibility.environment_lock_hash,
    )


def create_app(
    state: Path,
    static_root: Path | None = None,
    archive: Path = ROOT / "data/pit",
    *,
    desk_archive_kind: Literal["archived", "synthetic"] = "archived",
) -> FastAPI:
    fixtures = _fixtures()
    known_tickers = {item.request.ticker for item in fixtures.values()}
    review_db = state / "reviews.sqlite"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    watchlist_db = state / "watchlist.sqlite"
    paper_runs = SavedBacktestStore(state / "paper-runs.sqlite")
    with closing(sqlite3.connect(watchlist_db, autocommit=False)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS watchlist (ticker TEXT PRIMARY KEY)")
    app = FastAPI(title="AegisQuant Research Terminal", version="1.0.0")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.include_router(create_desk_router(state, archive, dataset_kind=desk_archive_kind))

    @app.exception_handler(PaperRunIntegrityError)
    async def broken_paper_receipt(_request: Request, _exc: PaperRunIntegrityError) -> JSONResponse:
        return JSONResponse({"detail": "Saved paper run failed integrity verification."}, 500)

    @app.middleware("http")
    async def same_origin(request: Request, call_next: RequestResponseEndpoint) -> Response:
        origin = request.headers.get("origin")
        if request.method in {"POST", "PUT", "DELETE"} and origin:
            parsed = urlsplit(origin)
            if parsed.scheme != request.url.scheme or parsed.netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Use the local terminal to submit changes."}, 403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path not in {"/docs", "/redoc", "/docs/oauth2-redirect"}:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'self'"
            )
        if request.url.path.startswith("/v1/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def selected(vintage: str) -> Fixture:
        if vintage not in fixtures:
            raise HTTPException(404, "Filing vintage is unavailable.")
        return fixtures[vintage]

    def check_ticker(ticker: str) -> None:
        if ticker not in known_tickers:
            raise HTTPException(404, "Company is unavailable in this dataset.")

    @app.get("/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ready", "dataset": "synthetic_fixtures", "execution": "paper_only"}

    @app.get("/v1/companies")
    def companies() -> list[dict[str, str]]:
        return [
            {
                "vintage": key,
                "ticker": item.request.ticker,
                "company": item.request.company_name,
                "as_of": item.request.as_of.isoformat(),
            }
            for key, item in fixtures.items()
        ]

    @app.post("/v1/workspace/plan")
    def prepare_workspace(
        question: WorkspaceQuestion | PaperRunSpecInput,
    ) -> PaperQuestionPlan | DossierQuestionPlan:
        if isinstance(question, PaperRunSpecInput):
            return PaperQuestionPlan(spec=question.spec)
        dossier_match = re.fullmatch(
            r"research ([A-Za-z0-9.-]+) as of (\d{4}-\d{2}-\d{2})[.]?",
            question.prompt,
            flags=re.IGNORECASE,
        )
        if dossier_match is not None:
            ticker, cutoff = dossier_match.groups()
            for vintage, fixture in fixtures.items():
                request = fixture.request
                if request.ticker == ticker.upper() and request.as_of.date().isoformat() == cutoff:
                    return DossierQuestionPlan(
                        vintage=vintage,
                        ticker=request.ticker,
                        company=request.company_name,
                        as_of=request.as_of,
                    )
            raise HTTPException(422, "No frozen company dossier matches that symbol and date.")
        try:
            return PaperQuestionPlan(spec=plan_paper_run(question.prompt))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/v1/workspace/runs")
    def list_paper_runs() -> tuple[PaperRunSummary, ...]:
        return paper_runs.list()

    @app.post("/v1/workspace/runs", status_code=201)
    def save_paper_run(command: PaperRunCommand | PaperRunSpecCommand) -> PaperRunView:
        try:
            return _paper_run_view(paper_runs.save(command))
        except PaperRunConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    def saved_paper_run(run_id: str) -> SavedPaperRun:
        try:
            return paper_runs.get(run_id)
        except PaperRunNotFound as exc:
            raise HTTPException(404, "Saved paper run is unavailable.") from exc

    @app.get("/v1/workspace/runs/{run_id}")
    def open_paper_run(run_id: str) -> PaperRunView:
        return _paper_run_view(saved_paper_run(run_id))

    @app.get("/v1/workspace/runs/{run_id}/receipt.json")
    def export_paper_run(run_id: str) -> Response:
        saved = saved_paper_run(run_id)
        return Response(
            saved.model_dump_json(),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="paper-{saved.summary.run_id}.json"'
            },
        )

    @app.get("/v1/workspace/runs/{run_id}/fills.csv")
    def export_paper_fills(run_id: str) -> PlainTextResponse:
        saved = saved_paper_run(run_id)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(
            (
                "cycle",
                "decision_at",
                "filled_at",
                "ticker",
                "side",
                "quantity",
                "price",
                "fee",
                "slippage",
            )
        )
        for row in _paper_run_view(saved).fills:
            fill = row.fill
            writer.writerow(
                (
                    row.cycle_id,
                    row.decision_at.isoformat(),
                    fill.filled_at.isoformat(),
                    fill.ticker,
                    fill.side,
                    fill.quantity,
                    fill.price,
                    fill.fee,
                    fill.slippage,
                )
            )
        return PlainTextResponse(
            output.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="fills-{saved.summary.run_id}.csv"'
            },
        )

    @app.get("/v1/workspace/comparison")
    def compare_paper_runs(previous: str, current: str) -> PaperRunComparison:
        try:
            return paper_runs.compare(previous, current)
        except PaperRunNotFound as exc:
            raise HTTPException(404, "Saved paper run is unavailable.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/v1/dossiers/{vintage}")
    def dossier(vintage: str) -> FundamentalResearchDossier:
        return _dossier(selected(vintage))

    @app.get("/v1/dossiers/{vintage}/report")
    def report(vintage: str) -> PlainTextResponse:
        result = _dossier(selected(vintage))
        return PlainTextResponse(
            dossier_markdown(result),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{vintage}-dossier.md"'},
        )

    @app.post("/v1/approvals", status_code=201)
    def approve(command: ApprovalCommand) -> ThesisApproval:
        try:
            return ThesisLedger(review_db).approve(
                _dossier(selected(command.vintage)),
                operation_id=command.operation_id,
                reviewer=command.reviewer,
                note=command.note,
            )
        except ThesisApprovalConflict as exc:
            raise _approved_conflict(exc) from exc
        except (ThesisLedgerError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/v1/reviews/{ticker}")
    def reviews(ticker: str, as_of: AwareDatetime) -> tuple[ThesisApproval, ...]:
        check_ticker(ticker)
        if not review_db.exists():
            return ()
        return read_thesis_reviews(review_db, ticker, as_of)

    @app.get("/v1/reviews/{ticker}/comparison")
    def compare(ticker: str, previous: int, current: int, as_of: AwareDatetime) -> dict[str, Any]:
        check_ticker(ticker)
        if not review_db.exists():
            raise HTTPException(404, "Save two revisions before comparing them.")
        try:
            return compare_live_thesis_versions(review_db, ticker, previous, current, as_of)
        except (ThesisLedgerError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc

    def archived(previous: Accession, current: Accession, as_of: AwareDatetime) -> FilingComparison:
        try:
            return compare_archived_filings(archive, previous, current, as_of=as_of)
        except (PITArchiveError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/v1/filings")
    def filing_catalog(as_of: AwareDatetime, cik: str | None = None) -> tuple[ArchivedFiling, ...]:
        try:
            return list_archived_filings(archive, as_of=as_of, cik=cik)
        except (PITArchiveError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/v1/filings/comparison")
    def filings(previous: Accession, current: Accession, as_of: AwareDatetime) -> ArchivedReview:
        comparison = archived(previous, current, as_of)
        return ArchivedReview(
            comparison=comparison, explanation=explain_filing_comparison(comparison)
        )

    @app.get("/v1/filings/restatement")
    def restatement(
        previous: Accession, current: Accession, as_of: AwareDatetime
    ) -> FilingRestatement:
        try:
            return compare_filing_restatement(archive, previous, current, as_of=as_of)
        except (PITArchiveError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/v1/filings/comparison.csv")
    def filing_csv(
        previous: Accession, current: Accession, as_of: AwareDatetime
    ) -> PlainTextResponse:
        comparison = archived(previous, current, as_of)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(
            (
                "metric",
                "status",
                "previous_period",
                "previous_value",
                "current_period",
                "current_value",
                "change",
                "change_unit",
                "sources",
                "cutoff",
            )
        )
        urls = {cell.fact_id: cell.source_url for cell in comparison.source_cells}
        for change in comparison.changes:
            before, after = change.previous, change.current
            sources = (before.source_ids if before else ()) + (after.source_ids if after else ())
            writer.writerow(
                (
                    change.metric,
                    change.status,
                    before.end if before else None,
                    before.value if before else None,
                    after.end if after else None,
                    after.value if after else None,
                    change.delta,
                    change.delta_unit,
                    " ".join(urls[source] for source in sources),
                    as_of.isoformat(),
                )
            )
        return PlainTextResponse(
            output.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=filing-comparison.csv"},
        )

    @app.get("/v1/watchlist")
    def watchlist() -> list[str]:
        with closing(sqlite3.connect(watchlist_db)) as db:
            return [
                str(row[0]) for row in db.execute("SELECT ticker FROM watchlist ORDER BY ticker")
            ]

    @app.put("/v1/watchlist/{ticker}")
    def watch(ticker: str) -> list[str]:
        check_ticker(ticker)
        with closing(sqlite3.connect(watchlist_db, autocommit=False)) as db, db:
            db.execute("INSERT INTO watchlist VALUES (?) ON CONFLICT DO NOTHING", (ticker,))
        return watchlist()

    @app.delete("/v1/watchlist/{ticker}")
    def unwatch(ticker: str) -> list[str]:
        check_ticker(ticker)
        with closing(sqlite3.connect(watchlist_db, autocommit=False)) as db, db:
            db.execute("DELETE FROM watchlist WHERE ticker = ?", (ticker,))
        return watchlist()

    @app.get("/v1/strategy/{study}")
    def strategy(study: Literal["factors", "events", "regime", "universe"]) -> dict[str, Any]:
        studies = {
            "factors": demo_factor_diagnostics,
            "events": demo_event_study,
            "regime": demo_regime,
            "universe": demo_universe,
        }
        return studies[study]().model_dump(mode="json")

    @app.get("/v1/research/replay-audit")
    def replay_audit() -> ResearchDeskReport:
        return _fixture_desk_report()

    @app.get("/v1/paper/backtest")
    def paper() -> dict[str, Any]:
        result = _backtest()
        latest = result.records[-1]
        return {
            "fund": result.fund_name,
            "start": result.start,
            "end": result.end,
            "metrics": result.metrics,
            "series": [
                {"as_of": record.case.as_of, "nav": nav, "benchmark_nav": benchmark}
                for record, nav, benchmark in zip(
                    result.records, result.nav, result.benchmark_nav, strict=True
                )
            ],
            "latest": run_summary(latest),
            "positions": portfolio_rows(latest),
            "attribution": attribute_backtest(result),
            "activity": graph_rows(latest),
            "evidence": evidence_rows(latest),
            "digest": result.digest(),
        }

    @app.get("/v1/experiments/forecast-baselines")
    def forecast_baselines() -> ForecastEvaluationReceipt:
        return evaluate_forecasts(demo_forecast_spec())

    @app.get("/v1/experiments/execution-costs")
    def execution_costs() -> ExecutionCostStudy:
        return _fixture_cost_study()

    if static_root is not None and static_root.is_dir():
        app.mount("/", StaticFiles(directory=static_root, html=True), name="terminal")
    return app


def main() -> None:
    import uvicorn

    state = Path(os.environ.get("AEGIS_TERMINAL_STATE", ROOT / "run_data/terminal"))
    static_root = ROOT / "apps/terminal/dist"
    if not (static_root / "index.html").is_file():
        raise SystemExit("Build the terminal first with npm ci && npm run build in apps/terminal.")
    port = int(os.environ.get("AEGIS_TERMINAL_PORT", "8765"))
    archive = Path(os.environ.get("AEGIS_PIT_ARCHIVE", ROOT / "data/pit"))
    desk_archive_kind = os.environ.get("AEGIS_DESK_ARCHIVE_KIND", "archived")
    if desk_archive_kind not in {"archived", "synthetic"}:
        raise SystemExit("AEGIS_DESK_ARCHIVE_KIND must be archived or synthetic.")
    uvicorn.run(
        create_app(
            state,
            static_root,
            archive,
            desk_archive_kind="archived" if desk_archive_kind == "archived" else "synthetic",
        ),
        host="127.0.0.1",
        port=port,
        access_log=False,
    )


if __name__ == "__main__":
    main()
