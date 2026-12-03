"""Capture or query the pinned CBO quarterly economic projection vintages."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from aegis.contracts import canonical_json
from aegis.pit_data.cbo import CBOArchiveError, capture_cbo_vintages, query_cbo_vintages


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture", help="Capture the three pinned CBO CSV files")
    capture.add_argument("--lake", type=Path, required=True)
    query = commands.add_parser("query", help="Read projected values from the local archive")
    query.add_argument("--lake", type=Path, required=True)
    query.add_argument("--as-of", required=True)
    query.add_argument("--quarter", required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "capture":
            result = [row.model_dump(mode="json") for row in capture_cbo_vintages(args.lake)]
        else:
            try:
                as_of = datetime.fromisoformat(args.as_of)
            except ValueError:
                parser.error("--as-of must be a timezone-aware ISO timestamp")
            result = [
                row.model_dump(mode="json")
                for row in query_cbo_vintages(args.lake, as_of=as_of, quarter=args.quarter)
            ]
    except CBOArchiveError as exc:
        parser.exit(2, f"{exc}\n")
    print(canonical_json(result))


if __name__ == "__main__":
    main()
