"""Deterministic prompt plans and integrity-checked local paper backtest receipts."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    StringConstraints,
    field_validator,
    model_validator,
)

from aegis.contracts import RiskPolicy, canonical_json, canonical_sha256
from aegis.data import DataIntegrityError, FixtureDataClient
from aegis.fund.backtest import BacktestMetrics, BacktestResult, backtest_fund
from aegis.fund.ledger import SQLiteRunLedger
from aegis.fund.spec import FundSpec, load_fund_spec

_ROOT = Path(__file__).resolve().parents[1]
_SUPPORTED = frozenset({"AAPL", "AMZN", "GOOGL", "MSFT", "NVDA"})
_FIRST_DAY, _LAST_DAY = date(2023, 1, 2), date(2025, 12, 31)
_EXAMPLE = "Backtest AAPL, MSFT from 2024-01-01 to 2024-03-31 weekly"
_PROMPT = re.compile(
    r"backtest[ \t]+(?P<tickers>[A-Z]{1,5}(?:[ \t]*,[ \t]*[A-Z]{1,5})*)"
    r"[ \t]+from[ \t]+(?P<start>[0-9]{4}-[0-9]{2}-[0-9]{2})"
    r"[ \t]+to[ \t]+(?P<end>[0-9]{4}-[0-9]{2}-[0-9]{2})"
    r"[ \t]+(?P<cadence>daily|weekly|monthly)(?P<stress>[ \t]+with doubled costs)?",
    re.IGNORECASE | re.ASCII,
)
OperationId = Annotated[
    str, StringConstraints(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
RunId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
Prompt = Annotated[str, StringConstraints(min_length=1, max_length=256, strip_whitespace=True)]


class PaperRunConflict(RuntimeError):
    """An operation ID already belongs to a different backtest plan."""


class PaperRunNotFound(KeyError):
    """No saved receipt has the requested ID."""


class PaperRunIntegrityError(RuntimeError):
    """A saved receipt or its index failed integrity checks."""


class PaperRunSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tickers: tuple[str, ...]
    start: date
    end: date
    cadence: Literal["daily", "weekly", "monthly"]
    cost_multiplier: Literal[1, 2] = 1

    @field_validator("start", "end", mode="before")
    @classmethod
    def require_calendar_date(cls, value: object) -> object:
        if type(value) is date or (
            isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)
        ):
            return value
        raise ValueError("Use a calendar date in YYYY-MM-DD format.")

    @field_validator("cost_multiplier", mode="before")
    @classmethod
    def require_whole_cost_multiplier(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("Use cost multiplier 1 or 2.")
        return value

    @field_validator("tickers")
    @classmethod
    def validate_universe(cls, tickers: tuple[str, ...]) -> tuple[str, ...]:
        names = tuple(ticker.strip().upper() for ticker in tickers)
        if not names or set(names) - _SUPPORTED or len(set(names)) != len(names):
            raise ValueError("Use unique tickers from AAPL, AMZN, GOOGL, MSFT and NVDA.")
        return tuple(sorted(names))

    @model_validator(mode="after")
    def validate_period(self) -> PaperRunSpec:
        if not _FIRST_DAY <= self.start <= self.end <= _LAST_DAY:
            raise ValueError("Use ordered dates from 2023-01-02 through 2025-12-31.")
        limit = 93 if self.cadence == "daily" else 366
        if (self.end - self.start).days + 1 > limit:
            raise ValueError(f"A {self.cadence} backtest may cover at most {limit} calendar days.")
        return self


def plan_paper_run(prompt: str) -> PaperRunSpec:
    """Accept only the documented local grammar and normalize its parameter order."""
    text = prompt.strip()
    match = _PROMPT.fullmatch(text) if len(text) <= 256 else None
    if match is None:
        raise ValueError(f"Use '{_EXAMPLE}' with an optional 'with doubled costs' suffix.")
    fields = match.groupdict()
    return PaperRunSpec.model_validate(
        {
            "tickers": tuple(fields["tickers"].split(",")),
            "start": fields["start"],
            "end": fields["end"],
            "cadence": fields["cadence"].lower(),
            "cost_multiplier": 2 if fields["stress"] else 1,
        }
    )


class PaperRunCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt: Prompt
    operation_id: OperationId


class PaperRunSpecInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    spec: PaperRunSpec


class PaperRunSpecCommand(PaperRunSpecInput):
    operation_id: OperationId


def _canonical_prompt(spec: PaperRunSpec) -> str:
    tickers = ", ".join(spec.tickers)
    stress = " with doubled costs" if spec.cost_multiplier == 2 else ""
    return f"Backtest {tickers} from {spec.start} to {spec.end} {spec.cadence}{stress}"


class PaperRunSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: RunId
    operation_id: OperationId
    prompt: Prompt
    created_at: AwareDatetime
    spec: PaperRunSpec
    metrics: BacktestMetrics
    dataset_hash: Digest
    result_digest: Digest


class SavedPaperRun(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["aegis-saved-paper-run-v1"] = "aegis-saved-paper-run-v1"
    summary: PaperRunSummary
    result: BacktestResult


class PaperRunDeltas(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    total_return: float
    benchmark_return: float
    max_drawdown: float
    total_turnover: float
    total_cost: float
    cycles: int


class PaperRunComparison(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    previous: PaperRunSummary
    current: PaperRunSummary
    deltas: PaperRunDeltas | None = None
    comparison_note: str | None = None


def _run_id(operation_id: str, spec: PaperRunSpec) -> str:
    return canonical_sha256({"operation_id": operation_id, "spec": spec, "grammar": "v1"})[:32]


def _build_identity(result: BacktestResult) -> tuple[str, str, str, str]:
    manifest = result.records[0].reproducibility
    return (
        manifest.dataset_hash,
        manifest.code_revision,
        manifest.code_tree_hash,
        manifest.environment_lock_hash,
    )


def _verify_binding(saved: SavedPaperRun) -> None:
    summary, result = saved.summary, saved.result
    if (
        not result.records
        or not isinstance(result.records[0].fund, FundSpec)
        or summary.run_id != _run_id(summary.operation_id, summary.spec)
        or summary.spec != plan_paper_run(summary.prompt)
        or summary.result_digest != result.digest()
        or summary.metrics != result.metrics
        or summary.spec.tickers != result.universe
        or (summary.spec.start, summary.spec.end, summary.spec.cadence)
        != (result.start, result.end, result.rebalance)
        or summary.dataset_hash != result.records[0].reproducibility.dataset_hash
    ):
        raise PaperRunIntegrityError("Saved backtest inputs and result do not match their receipt.")
    identity = _build_identity(result)
    if any(
        (
            cycle.reproducibility.dataset_hash,
            cycle.reproducibility.code_revision,
            cycle.reproducibility.code_tree_hash,
            cycle.reproducibility.environment_lock_hash,
        )
        != identity
        or cycle.case.mode != "historical"
        or cycle.opening_execution is None
        or cycle.fund != result.records[0].fund
        for cycle in result.records
    ):
        raise PaperRunIntegrityError(
            "Saved cycles do not share a historical dataset and engine build."
        )


def _encode(saved: SavedPaperRun) -> tuple[str, str]:
    payload = canonical_json(saved)
    return payload, hashlib.sha256(payload.encode()).hexdigest()


_SavedRow = tuple[str, str, str, str, str]
_COLUMNS = "run_id, operation_id, created_at, receipt_json, receipt_hash"


def _decode(row: _SavedRow) -> SavedPaperRun:
    run_id, operation_id, created_at, payload, digest = row
    if not isinstance(payload, str) or hashlib.sha256(payload.encode()).hexdigest() != digest:
        raise PaperRunIntegrityError(f"Content hash mismatch for saved backtest {run_id}.")
    try:
        saved = SavedPaperRun.model_validate_json(payload)
        _verify_binding(saved)
    except ValueError as exc:
        raise PaperRunIntegrityError(f"Invalid receipt for saved backtest {run_id}.") from exc
    summary = saved.summary
    if (summary.run_id, summary.operation_id, summary.created_at.isoformat()) != (
        run_id,
        operation_id,
        created_at,
    ):
        raise PaperRunIntegrityError(f"Index mismatch for saved backtest {run_id}.")
    return saved


class SavedBacktestStore:
    """Append-only receipts with atomic operation-ID binding and verified reads."""

    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS saved_paper_runs (
                  run_id TEXT PRIMARY KEY, operation_id TEXT UNIQUE NOT NULL,
                  created_at TEXT NOT NULL, receipt_json TEXT NOT NULL, receipt_hash TEXT NOT NULL
                )
            """)

    def save(self, command: PaperRunCommand | PaperRunSpecCommand) -> SavedPaperRun:
        if isinstance(command, PaperRunSpecCommand):
            spec = command.spec
            prompt = _canonical_prompt(spec)
        else:
            prompt = command.prompt
            spec = plan_paper_run(prompt)
        with closing(sqlite3.connect(self._path)) as connection:
            existing = self._existing(connection, command.operation_id, spec)
        if existing is not None:
            return existing

        fund = load_fund_spec(_ROOT / "configs/funds/demo-fund.yaml")
        costs = {
            name: getattr(fund.risk, name) * spec.cost_multiplier
            for name in ("commission_bps", "slippage_bps")
        }
        risk = RiskPolicy.model_validate(fund.risk.model_dump() | costs)
        fund = fund.model_copy(update={"risk": risk, "rebalance": spec.cadence})
        fixtures = FixtureDataClient(_ROOT / "data/fixtures")
        with TemporaryDirectory(prefix="aegis-saved-paper-") as directory:
            try:
                result = backtest_fund(
                    fund,
                    list(spec.tickers),
                    spec.start,
                    spec.end,
                    fixtures,
                    SQLiteRunLedger(Path(directory) / "cycles.sqlite"),
                )
            except DataIntegrityError as exc:
                raise ValueError(
                    f"The sealed fixture cannot complete this backtest: {exc}"
                ) from exc
        summary = PaperRunSummary(
            run_id=_run_id(command.operation_id, spec),
            operation_id=command.operation_id,
            prompt=prompt,
            created_at=datetime.now(UTC),
            spec=spec,
            metrics=result.metrics,
            dataset_hash=fixtures.dataset_hash,
            result_digest=result.digest(),
        )
        saved = SavedPaperRun(summary=summary, result=result)
        _verify_binding(saved)
        payload, digest = _encode(saved)
        with closing(sqlite3.connect(self._path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = self._existing(connection, command.operation_id, spec)
            if existing is not None:
                return existing
            connection.execute(
                "INSERT INTO saved_paper_runs VALUES (?, ?, ?, ?, ?)",
                (
                    summary.run_id,
                    summary.operation_id,
                    summary.created_at.isoformat(),
                    payload,
                    digest,
                ),
            )
        return saved

    @staticmethod
    def _existing(
        connection: sqlite3.Connection, operation_id: str, spec: PaperRunSpec
    ) -> SavedPaperRun | None:
        row = connection.execute(
            f"SELECT {_COLUMNS} FROM saved_paper_runs WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if row is None:
            return None
        saved = _decode(row)
        if saved.summary.spec != spec:
            raise PaperRunConflict(
                "This operation ID already belongs to a different backtest plan."
            )
        return saved

    def list(self) -> tuple[PaperRunSummary, ...]:
        with closing(sqlite3.connect(self._path)) as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM saved_paper_runs ORDER BY created_at DESC, run_id DESC"
            )
            return tuple(_decode(row).summary for row in rows)

    def get(self, run_id: str) -> SavedPaperRun:
        with closing(sqlite3.connect(self._path)) as connection:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM saved_paper_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        if row is None:
            raise PaperRunNotFound(run_id)
        return _decode(row)

    def compare(self, previous_id: str, current_id: str) -> PaperRunComparison:
        previous, current = self.get(previous_id), self.get(current_id)
        note = _comparison_note(previous, current)
        deltas = None
        if note is None:
            left, right = previous.summary.metrics, current.summary.metrics
            deltas = PaperRunDeltas(
                total_return=right.total_return - left.total_return,
                benchmark_return=right.benchmark_return - left.benchmark_return,
                max_drawdown=right.max_drawdown - left.max_drawdown,
                total_turnover=right.total_turnover - left.total_turnover,
                total_cost=right.total_cost - left.total_cost,
                cycles=right.cycles - left.cycles,
            )
        return PaperRunComparison(
            previous=previous.summary, current=current.summary, deltas=deltas, comparison_note=note
        )


def _comparison_note(previous: SavedPaperRun, current: SavedPaperRun) -> str | None:
    left, right = previous.result, current.result
    if previous.summary.spec.model_dump(exclude={"cost_multiplier"}) != (
        current.summary.spec.model_dump(exclude={"cost_multiplier"})
    ):
        return "Ticker sets, dates and rebalance cadence must match to calculate deltas."
    if _build_identity(left) != _build_identity(right):
        return "The dataset, engine build or environment lock changed between runs."
    left_fund, right_fund = left.records[0].fund, right.records[0].fund
    if not isinstance(left_fund, FundSpec) or not isinstance(right_fund, FundSpec):
        return "The paper fund configuration is unavailable for comparison."
    exclude = {"risk": {"slippage_bps", "commission_bps"}}
    if left_fund.model_dump(exclude=exclude) != right_fund.model_dump(exclude=exclude):
        return "The benchmark, capital or non-cost policy changed between runs."
    for field in ("slippage_bps", "commission_bps"):
        left_cost = getattr(left_fund.risk, field) / previous.summary.spec.cost_multiplier
        right_cost = getattr(right_fund.risk, field) / current.summary.spec.cost_multiplier
        if left_cost != right_cost:
            return "The base transaction-cost assumptions changed between runs."
    left_grid = tuple((item.case.as_of, item.snapshot.content_hash) for item in left.records)
    right_grid = tuple((item.case.as_of, item.snapshot.content_hash) for item in right.records)
    if left_grid != right_grid or left.benchmark_nav != right.benchmark_nav:
        return "The decision or benchmark observations differ between runs."
    return None
