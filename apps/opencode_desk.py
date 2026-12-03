"""Run the explicitly selected OpenCode and Jev free filing research pair."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from aegis.contracts import canonical_json
from aegis.harness.desk_contracts import DeskPacket
from aegis.harness.desk_learning import configured_desk_policy
from aegis.harness.desk_opencode import JevReviewer, OpenCodeAnalyst, console_key
from aegis.harness.desk_provider import DeskModelProviderError
from aegis.harness.desk_selection import ANALYST_BUDGETS, SelectionProof
from aegis.harness.model_desk import failed_desk_receipt, run_desk, verify_desk_receipt
from apps.model_desk import _new_output, _read_file, _write_new


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    run = subcommands.add_parser("run", help="Use the exact analyst and reviewer free models")
    run.add_argument(
        "--opencode", type=Path, required=True, help="Trusted official OpenCode binary"
    )
    run.add_argument("--packet", type=Path, required=True, help="Eligible evidence packet JSON")
    run.add_argument("--out", type=Path, required=True, help="New durable receipt JSON")
    run.add_argument(
        "--response-mode",
        choices=tuple(ANALYST_BUDGETS),
        default="selection-v1",
        help="Pin the compact analyst token budget while keeping the reviewer budget fixed",
    )
    run.add_argument(
        "--use-console-key",
        action="store_true",
        help="Explicitly use OPENCODE_API_KEY for the two free OpenCode paths",
    )
    options = parser.parse_args(argv)

    try:
        out = _new_output(options.out)
        packet = DeskPacket.model_validate_json(_read_file(options.packet))
        try:
            key = console_key(options.use_console_key)
            analyst = OpenCodeAnalyst(options.opencode, api_key=key)
            reviewer = JevReviewer(api_key=key)
        except DeskModelProviderError as exc:
            print(str(exc), file=sys.stderr)
            receipt = failed_desk_receipt(
                packet,
                "provider_configuration",
                selection=SelectionProof(protocol=options.response_mode),
            )
        else:
            try:
                policy = configured_desk_policy(packet.dataset_kind)
            except (ValueError, OSError):
                receipt = failed_desk_receipt(
                    packet,
                    "policy_configuration",
                    selection=SelectionProof(protocol=options.response_mode),
                )
            else:
                receipt = run_desk(
                    packet,
                    analyst,
                    reviewer=reviewer,
                    policy_release=policy,
                    response_mode=options.response_mode,
                )
        verify_desk_receipt(receipt, packet)
        body = canonical_json(receipt) + "\n"
        _write_new(out, body)
        print(body, end="")
        return int(receipt.error is not None)
    except FileExistsError:
        parser.exit(2, "Choose a new receipt path.\n")
    except (ValidationError, ValueError):
        parser.exit(2, "The evidence packet or receipt failed integrity validation.\n")
    except OSError:
        parser.exit(2, "The evidence packet or receipt could not be read or written.\n")


if __name__ == "__main__":
    raise SystemExit(main())
