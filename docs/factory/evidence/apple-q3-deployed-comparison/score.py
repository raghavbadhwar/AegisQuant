"""Reproduce the in-product Apple paired scores and check the native packet bindings."""

import json
import sys
from pathlib import Path

from aegis.contracts import canonical_json, canonical_sha256
from aegis.harness.desk_qualification import (
    QualificationManifest,
    QualificationOutcome,
    QualificationSuite,
    qualify_desk,
)
from aegis.harness.model_desk import DeskReceipt
from aegis.quant_research.hashing import build_hashed

ROOT = Path(__file__).resolve().parent
FROZEN = ROOT.parent / "apple-q3-exploration"
ROUTES = ("full-quote", "selection-v1")
MODEL = (
    "qwen3-4b-instruct-2507-q4_k_m@sha256:"
    "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"
)
TRADINGAGENTS = "121265d18d467ac717f7af99cb0d669c15d2e73c"


def manifest(path: Path, route: str, suite: QualificationSuite) -> QualificationManifest:
    outcomes = tuple(
        QualificationOutcome(
            case_id=case.case_id,
            receipt=DeskReceipt.model_validate_json(
                (path / route / f"{case.case_id}.json").read_bytes()
            ),
        )
        for case in suite.cases
    )
    for item in outcomes:
        receipt = item.receipt
        assert (receipt.selection is not None) == (route == "selection-v1")
        assert receipt.attempts
        for attempt in receipt.attempts:
            if attempt.model is not None:
                assert attempt.model == attempt.requested_model == MODEL
            else:
                assert attempt.status == "failed"
    return build_hashed(QualificationManifest, route_id=route, outcomes=outcomes)


def check_native(path: Path, suite: QualificationSuite) -> list[dict]:
    statuses = []
    for case in suite.cases:
        bundle = json.loads((path / "native" / f"{case.case_id}.json").read_bytes())
        assert bundle["revision"] == TRADINGAGENTS
        (run,) = bundle["runs"]
        assert run["case_id"] == case.case_id
        assert run["packet_sha256"] == canonical_sha256(case.packet)
        assert run["model"] == MODEL and run["mode"] == "loopback"
        assert all(call["model"] == MODEL and call["stream"] for call in run["calls"])
        eligible = [
            {"source_id": item.source_id, "content_hash": item.content_hash}
            for item in case.packet.eligible()
        ]
        assert run["eligible"] == eligible
        assert run["withheld_source_ids"] == [
            item.source_id for item in case.packet.evidence if item.available_at > case.packet.as_of
        ]
        statuses.append(
            {
                "case_id": case.case_id,
                "status": run["outcome"]["status"],
                "count_model_calls": len(run["calls"]),
                "wall_ms": run["wall_ms"],
            }
        )
    return statuses


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) == 2 else ROOT
    output = {}
    for name in ("current", "cutoff"):
        suite = QualificationSuite.model_validate_json((FROZEN / f"{name}.suite.json").read_bytes())
        full, compact = [manifest(path, route, suite) for route in ROUTES]
        output[name] = {
            "full_quote_vs_compact": qualify_desk(suite, full, compact),
            "literal_vs_compact": qualify_desk(suite, "deterministic", compact),
            "tradingagents": check_native(path, suite),
        }
    print(canonical_json(output))


if __name__ == "__main__":
    main()
