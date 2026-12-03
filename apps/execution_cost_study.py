"""Rerun the bundled illustrative paper backtest under base and stressed execution costs."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from aegis.data import FixtureDataClient
from aegis.fund.ledger import SQLiteRunLedger
from aegis.fund.spec import load_fund_spec
from aegis.research_lab.execution_costs import execute_cost_study

_ROOT = Path(__file__).resolve().parents[1]


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new experiment output directory")
    parser.add_argument("--fund", type=Path, default=_ROOT / "configs/funds/demo-fund.yaml")
    parser.add_argument("--tickers", default="AAPL,MSFT,NVDA,AMZN,GOOGL")
    parser.add_argument("--start", type=date.fromisoformat, default=date(2024, 1, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2024, 3, 31))
    parser.add_argument("--stress-multiplier", type=float, default=2.0)
    options = parser.parse_args(argv)

    try:
        fund = load_fund_spec(options.fund)
        data = FixtureDataClient(_ROOT / "data/fixtures")
        options.out.mkdir(parents=True, exist_ok=False)
        result = execute_cost_study(
            fund,
            options.tickers.split(","),
            options.start,
            options.end,
            data,
            base_ledger=SQLiteRunLedger(options.out / "base.sqlite"),
            stress_ledger=SQLiteRunLedger(options.out / "stress.sqlite"),
            stress_multiplier=options.stress_multiplier,
        )
        pending = options.out / "receipt.json.tmp"
        pending.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
        pending.replace(options.out / "receipt.json")
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f"Execution cost study failed: {exc}\n")
    print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
