"""Run the model-backed evidence desk and verify its local receipts offline."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from aegis.contracts import canonical_json
from aegis.harness.desk_checkpoint import DeskCheckpoint, DeskCheckpointError
from aegis.harness.desk_contracts import DeskAnswer, DeskPacket
from aegis.harness.desk_evidence import filing_desk_packet
from aegis.harness.desk_learning import (
    DeskLearningReport,
    DeskObservation,
    DeskRelease,
    approve_desk_policy,
    learn_desk_policy,
    observation,
)
from aegis.harness.desk_promotion import (
    ArchivedDeskRelease,
    approve_archived_desk_policy,
    load_archived_observations,
    load_desk_policy_release,
)
from aegis.harness.model_desk import DeskReceipt, run_configured_desk, verify_desk_receipt
from aegis.pit_data.archive import PITArchiveError


def _new_output(path: Path) -> Path:
    path = path.parent.resolve(strict=True) / path.name
    if path.exists() or path.is_symlink():
        raise FileExistsError("choose a new receipt path")
    return path


def _write_new(path: Path, payload: str) -> None:
    with TemporaryDirectory(prefix=".model-desk-", dir=path.parent) as directory:
        staged = Path(directory) / "receipt.json"
        staged.touch(mode=0o600, exist_ok=False)
        with staged.open("w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(staged, path)


def _read_file(path: Path) -> bytes:
    if not path.is_file():
        raise OSError("provide a regular JSON file")
    return path.read_bytes()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Run the desk and save a new receipt")
    run.add_argument("--packet", required=True, type=Path, help="PIT evidence packet JSON")
    run.add_argument("--out", required=True, type=Path, help="New receipt JSON path")
    run.add_argument("--journal", type=Path, help="Private local checkpoint journal for this run")
    verify = commands.add_parser("verify", help="Verify a saved receipt without model access")
    verify.add_argument("receipt", type=Path)
    verify.add_argument("--packet", type=Path, help="Original evidence packet to verify against")
    filing = commands.add_parser("filing-packet", help="Build a packet from two archived filings")
    filing.add_argument("--root", required=True, type=Path, help="Local point-in-time archive")
    filing.add_argument("--previous", required=True, help="Earlier filing accession")
    filing.add_argument("--current", required=True, help="Later filing accession")
    filing.add_argument("--as-of", required=True, type=datetime.fromisoformat)
    filing.add_argument("--question", required=True)
    filing.add_argument("--dataset-kind", required=True, choices=("archived", "synthetic"))
    filing.add_argument("--out", required=True, type=Path, help="New evidence packet JSON path")
    observe = commands.add_parser("observe", help="Bind an analyst's reference to a desk run")
    for argument in ("packet", "receipt", "reference", "out"):
        observe.add_argument(f"--{argument}", required=True, type=Path)
    observe.add_argument("--reviewer", required=True)
    evolve = commands.add_parser("evolve", help="Probe and compose changes, then score holdout")
    evolve.add_argument("--discovery", required=True, type=Path, nargs="+")
    evolve.add_argument("--holdout", required=True, type=Path, nargs="+")
    evolve.add_argument("--parent", type=Path)
    evolve.add_argument("--out", required=True, type=Path)
    approve = commands.add_parser("approve", help="Approve a passing report for explicit use")
    approve.add_argument("--report", required=True, type=Path)
    approve.add_argument("--approver", required=True)
    approve.add_argument("--out", required=True, type=Path)
    approve.add_argument(
        "--discovery", type=Path, nargs="+", help="Archived discovery observations"
    )
    approve.add_argument("--holdout", type=Path, nargs="+", help="Archived holdout observations")
    approve.add_argument("--parent", type=Path, help="Previous verified archived release, if any")
    args = parser.parse_args(argv)

    try:
        if args.command == "observe":
            observed = observation(
                DeskPacket.model_validate_json(_read_file(args.packet)),
                DeskReceipt.model_validate_json(_read_file(args.receipt)),
                DeskAnswer.model_validate_json(_read_file(args.reference)),
                args.reviewer.strip(),
            )
            _write_new(_new_output(args.out), canonical_json(observed) + "\n")
            return 0
        if args.command == "evolve":
            discovery = [DeskObservation.model_validate_json(_read_file(p)) for p in args.discovery]
            holdout = [DeskObservation.model_validate_json(_read_file(p)) for p in args.holdout]
            parent = (
                load_desk_policy_release(args.parent, dataset_kind=discovery[0].packet.dataset_kind)
                if args.parent
                else None
            )
            report = learn_desk_policy(discovery, holdout, parent=parent)
            _write_new(_new_output(args.out), canonical_json(report) + "\n")
            return 0 if report.passes() else 1
        if args.command == "approve":
            report = DeskLearningReport.model_validate_json(_read_file(args.report))
            approver, approved_at = args.approver.strip(), datetime.now(UTC)
            release: DeskRelease | ArchivedDeskRelease
            if report.dataset_kind == "archived":
                if not args.discovery or not args.holdout:
                    raise ValueError(
                        "Archived approval requires both discovery and holdout observations."
                    )
                approved_parent = (
                    load_desk_policy_release(args.parent, dataset_kind="archived")
                    if args.parent
                    else None
                )
                if approved_parent is not None and not isinstance(
                    approved_parent, ArchivedDeskRelease
                ):
                    raise ValueError(
                        "An archived report requires a verified archived parent release."
                    )
                archived_discovery, archived_holdout = load_archived_observations(
                    args.discovery, args.holdout
                )
                release = approve_archived_desk_policy(
                    report,
                    approver,
                    approved_at,
                    discovery=archived_discovery,
                    holdout=archived_holdout,
                    parent=approved_parent,
                )
            else:
                if args.discovery or args.holdout or args.parent:
                    raise ValueError("Replay observations and parent are for archived approval.")
                release = approve_desk_policy(report, approver, approved_at)
            _write_new(_new_output(args.out), canonical_json(release) + "\n")
            return 0
        if args.command == "filing-packet":
            out = _new_output(args.out)
            filing_packet = filing_desk_packet(
                args.root,
                args.previous,
                args.current,
                as_of=args.as_of,
                question=args.question,
                dataset_kind=args.dataset_kind,
            )
            _write_new(out, canonical_json(filing_packet) + "\n")
            return 0

        packet = (
            DeskPacket.model_validate_json(_read_file(args.packet))
            if args.packet is not None
            else None
        )
        if args.command == "verify":
            receipt = DeskReceipt.model_validate_json(_read_file(args.receipt))
            verify_desk_receipt(receipt, packet)
            print(
                canonical_json(
                    {
                        "verified": True,
                        "receipt_hash": receipt.receipt_hash,
                        "status": receipt.status,
                        "error": receipt.error,
                    }
                )
            )
            return 0

        assert packet is not None
        out = _new_output(args.out)
        if args.journal is not None and args.journal.resolve() == out:
            raise DeskCheckpointError("Use distinct journal and receipt paths.")
        checkpoint_context = (
            DeskCheckpoint.open(args.journal, packet) if args.journal is not None else nullcontext()
        )
        with checkpoint_context as checkpoint:
            if checkpoint is None:
                receipt = run_configured_desk(packet)
            else:
                receipt = checkpoint.finish(run_configured_desk(packet, checkpoint=checkpoint))
            payload = canonical_json(receipt) + "\n"
            _write_new(out, payload)
        print(payload, end="")
        return int(receipt.error is not None)
    except DeskCheckpointError as exc:
        parser.exit(2, f"{exc}\n")
    except ValidationError:
        if args.command in {"evolve", "approve"}:
            parser.exit(2, "Desk learning failed schema or replay integrity validation.\n")
        parser.exit(2, "Desk packet or receipt failed schema or integrity validation.\n")
    except FileExistsError:
        parser.exit(2, "Choose a new output path.\n")
    except OSError:
        parser.exit(2, "Desk packet or receipt file could not be read or written.\n")
    except PITArchiveError:
        parser.exit(2, "The filing archive failed provenance verification.\n")
    except ValueError as exc:
        if args.command in {"observe", "evolve", "approve"}:
            parser.exit(2, f"Desk learning validation failed. {exc}\n")
        if args.command == "verify":
            parser.exit(2, "Desk receipt failed integrity verification.\n")
        if args.command == "filing-packet":
            parser.exit(2, "Filing packet failed the point-in-time evidence checks.\n")
        parser.exit(2, "Desk run failed validation.\n")


if __name__ == "__main__":
    raise SystemExit(main())
