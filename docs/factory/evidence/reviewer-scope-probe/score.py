"""Verify both reviewer prompts with the identical label and packet per case."""

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from scope_review import SCOPE_REVIEWER_PROMPT

from aegis.contracts import canonical_json
from aegis.harness import model_desk
from aegis.harness.desk_contracts import DeskAnswer, DeskPacket
from aegis.harness.desk_qualification import (
    QualificationCase,
    QualificationManifest,
    QualificationOutcome,
    QualificationSuite,
    qualify_desk,
)
from aegis.quant_research.hashing import build_hashed

ROOT = Path(__file__).resolve().parent


def single_case_suite(case: QualificationCase) -> QualificationSuite:
    return build_hashed(
        QualificationSuite,
        suite_id=f"scope-probe-{case.case_id}",
        dataset_kind=case.packet.dataset_kind,
        cases=(case,),
    )


def route_receipt(label: str, path: Path, case: QualificationCase) -> model_desk.DeskReceipt:
    receipt = model_desk.DeskReceipt.model_validate_json(
        (path / f"{case.case_id}.json").read_bytes()
    )
    assert receipt.selection is not None, label
    return receipt


def score(
    label: str,
    receipt: model_desk.DeskReceipt,
    case: QualificationCase,
    *,
    reviewer_prompt: str,
):
    manifest = build_hashed(
        QualificationManifest,
        route_id=label,
        outcomes=(QualificationOutcome(case_id=case.case_id, receipt=receipt),),
    )
    with patch.object(model_desk, "REVIEWER_PROMPT", reviewer_prompt):
        report = qualify_desk(single_case_suite(case), "deterministic", manifest)
    return report.cases[0].right


def main() -> None:
    original = model_desk.REVIEWER_PROMPT
    frozen_sources = json.loads((ROOT / "references/source-packet-files.json").read_bytes())
    probes = []
    for case_id, source in sorted(frozen_sources.items()):
        body = (ROOT / "packets" / f"{case_id}.json").read_bytes()
        assert hashlib.sha256(body).hexdigest() == source["packet_file_sha256"]
        packet = DeskPacket.model_validate_json(body)
        assert [item.source_id for item in packet.eligible()] == source["eligible_ids"]
        answer = DeskAnswer.model_validate_json(
            (ROOT / "references" / f"{case_id}.reference.json").read_bytes()
        )
        assert answer.status == source["reference_status"]
        probes.append(
            (
                "source-disjoint-development",
                build_hashed(
                    QualificationCase,
                    case_id=case_id,
                    packet=packet,
                    reference=answer,
                    reviewer_id="independent-agent-finance-packet-review",
                ),
                ROOT / "shipped",
            )
        )
    apple = QualificationSuite.model_validate_json(
        (ROOT.parent / "apple-q3-exploration/current.suite.json").read_bytes()
    )
    for case in apple.cases:
        if case.case_id in {"apple-q3-receivables-withheld", "apple-q3-inventory"}:
            probes.append(
                (
                    "apple-development",
                    case,
                    ROOT.parent / "apple-q3-deployed-comparison/selection-v1",
                )
            )
    results = {}
    for group, case, shipped_path in probes:
        shipped = route_receipt("selection-v1", shipped_path, case)
        scoped = route_receipt("scope-review-experiment", ROOT / "scope-review", case)
        results[case.case_id] = {
            "group": group,
            "case_hash": case.content_hash,
            "same_analyst_input": shipped.attempts[0].input_hash == scoped.attempts[0].input_hash,
            "same_analyst_response": shipped.attempts[0].response_hash
            == scoped.attempts[0].response_hash,
            "shipped": score("selection-v1", shipped, case, reviewer_prompt=original),
            "scope_review": score(
                "scope-review-experiment", scoped, case, reviewer_prompt=SCOPE_REVIEWER_PROMPT
            ),
        }
    print(canonical_json(results))


if __name__ == "__main__":
    main()
