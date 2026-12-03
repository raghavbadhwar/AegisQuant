"""Offline backup, verification and restore for the local research terminal."""

from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from aegis.contracts import canonical_json
from aegis.fundamentals.thesis import ThesisLedgerError
from aegis.pit_data.archive import PITArchiveError
from apps.terminal_runs import PaperRunIntegrityError
from apps.workspace_backup import (
    WorkspaceBackupError,
    backup_workspace,
    restore_workspace,
    verify_workspace,
)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="Export a quiesced workspace")
    backup.add_argument("--state", type=Path, required=True)
    backup.add_argument("--archive", type=Path, required=True)
    backup.add_argument("--archive-kind", choices=("archived", "synthetic"), required=True)
    backup.add_argument("--quiesced", action="store_true", required=True)
    backup.add_argument("destination", type=Path)
    verify = commands.add_parser("verify", help="Verify a workspace bundle offline")
    restore = commands.add_parser("restore", help="Publish a verified workspace at a fresh path")
    for command in (verify, restore):
        command.add_argument("bundle", type=Path)
        command.add_argument("--sha256", help="Expected manifest digest from the backup receipt")
    restore.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            receipt = backup_workspace(
                args.state,
                args.archive,
                args.destination,
                archive_kind=args.archive_kind,
                quiesced=args.quiesced,
            )
        elif args.command == "verify":
            receipt = verify_workspace(args.bundle, expected_sha256=args.sha256)
        else:
            receipt = restore_workspace(args.bundle, args.destination, expected_sha256=args.sha256)
    except WorkspaceBackupError as exc:
        parser.exit(2, f"{exc}\n")
    except (
        OSError,
        sqlite3.Error,
        ValueError,
        PITArchiveError,
        ThesisLedgerError,
        PaperRunIntegrityError,
    ):
        parser.exit(2, "Workspace operation failed integrity verification or local access.\n")
    print(canonical_json(asdict(receipt)))


if __name__ == "__main__":
    main()
