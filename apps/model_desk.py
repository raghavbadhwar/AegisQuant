"""Run the model-backed evidence desk and verify its local receipts offline."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from aegis.contracts import canonical_json
from aegis.harness.desk_contracts import DeskPacket
from aegis.harness.desk_evidence import filing_desk_packet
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
    args = parser.parse_args(argv)

    try:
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
        receipt = run_configured_desk(packet)
        payload = canonical_json(receipt) + "\n"
        _write_new(out, payload)
        print(payload, end="")
        return int(receipt.error is not None)
    except ValidationError:
        parser.exit(2, "Desk packet or receipt failed schema or integrity validation.\n")
    except FileExistsError:
        parser.exit(2, "Choose a new output path.\n")
    except OSError:
        parser.exit(2, "Desk packet or receipt file could not be read or written.\n")
    except PITArchiveError:
        parser.exit(2, "The filing archive failed provenance verification.\n")
    except ValueError:
        if args.command == "verify":
            parser.exit(2, "Desk receipt failed integrity verification.\n")
        if args.command == "filing-packet":
            parser.exit(2, "Filing packet failed the point-in-time evidence checks.\n")
        parser.exit(2, "Desk run failed validation.\n")


if __name__ == "__main__":
    raise SystemExit(main())
