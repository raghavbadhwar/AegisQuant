"""Local operator commands for review ledger backup and restore."""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import asdict
from pathlib import Path

from aegis.contracts import canonical_json
from aegis.fundamentals.review_backup import (
    backup_review_ledger,
    restore_review_backup,
    verify_review_backup,
)
from aegis.fundamentals.thesis import ThesisLedgerError


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="Copy committed state to a new standalone file")
    backup.add_argument("ledger", type=Path)
    backup.add_argument("destination", type=Path)
    verify = commands.add_parser("verify", help="Check a closed backup offline")
    verify.add_argument("snapshot", type=Path)
    restore = commands.add_parser("restore", help="Verify and restore to a new ledger path")
    restore.add_argument("snapshot", type=Path)
    restore.add_argument("destination", type=Path)
    for command in (verify, restore):
        command.add_argument("--sha256", help="Expected digest from the original backup receipt")
    args = parser.parse_args()
    try:
        if args.command == "backup":
            receipt = backup_review_ledger(args.ledger, args.destination)
        elif args.command == "verify":
            receipt = verify_review_backup(args.snapshot, expected_sha256=args.sha256)
        else:
            receipt = restore_review_backup(
                args.snapshot, args.destination, expected_sha256=args.sha256
            )
    except (OSError, sqlite3.Error, ThesisLedgerError) as exc:
        parser.exit(2, f"{exc}\n")
    print(canonical_json(asdict(receipt)))


if __name__ == "__main__":
    main()
