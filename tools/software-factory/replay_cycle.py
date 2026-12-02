"""Replay the recorded agent submissions through the real factory and verifier."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def response(req, drill):
    step = req["task"]["id"]
    role = req["task"]["role"]
    if role in {"build", "test"}:
        files = {
            p: (ROOT / "first_cycle" / Path(p).name).read_text()
            for p in req["task"]["owns"]
        }
        if drill == "repair" and step == "implementation":
            key = next(iter(files))
            old = "delta=new.value - old.value"
            assert old in files[key]
            files[key] = files[key].replace(old, "delta=old.value - new.value")
        return {
            "files": files,
            "summary": "Recorded first-cycle submission. Independent boundary tests are included in the QA lane.",
        }
    if role == "research":
        return {
            "summary": "Two frozen primary-source excerpts support the input and arithmetic boundaries.",
            "findings": [
                {
                    "claim": "Entity-wide aggregates are an appropriate initial scope. Specific segment evidence needs its own source context.",
                    "source_id": "sec-xbrl-scope",
                    "excerpt": "Apply to the entire filing entity",
                },
                {
                    "claim": "Decimal supports exact representation of decimal values. Division needs an explicit precision policy.",
                    "source_id": "decimal-exact",
                    "excerpt": "Decimal numbers can be represented exactly.",
                },
            ],
        }
    if role == "review":
        if drill == "review" and step == "examination":
            return {
                "decision": "reject",
                "summary": "Injected review drill. Add an explicit contract note to the module.",
                "reasons": [
                    "Clarify in the module that the caller selects as-filed facts."
                ],
            }
        return {
            "decision": "approve",
            "summary": "Recorded review qualifies the pure-function patch for human review.",
            "reasons": [
                "Point-in-time and issuer checks are exercised by the independent cases.",
                "Decimal percentage-point changes and amount deltas retain their source IDs.",
                "A real issuer filing, source-anchor verification and normal-entry-point integration are still needed before analyst release.",
            ],
        }
    raise ValueError("unexpected recorded role")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--state", required=True, type=Path)
    ap.add_argument("--drill", choices=["normal", "repair", "review"], default="normal")
    args, extra = ap.parse_known_args()
    state = args.state.resolve()
    if state.exists() and any(state.iterdir()):
        ap.error(
            "replay needs an empty state directory; use factory.py to resume a live run"
        )
    cmd = [
        sys.executable,
        str(ROOT / "factory.py"),
        "--repo",
        str(args.repo),
        "--state",
        str(state),
        "--provider",
        "exchange",
        *extra,
    ]
    for _ in range(14):
        p = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if p.returncode != 2:
            print(p.stdout, end="")
            print(p.stderr, file=sys.stderr, end="")
            return p.returncode
        count = 0
        for path in sorted((state / "exchange").glob("*/*.request.json")):
            dest = path.with_name(path.name.replace(".request.json", ".json"))
            if dest.exists():
                continue
            req = json.loads(path.read_text())
            answer = response(req, args.drill)
            if args.drill == "review" and req["task"]["id"].endswith("-repair"):
                for name in answer["files"]:
                    answer["files"][name] = answer["files"][name].replace(
                        "Comparable as-filed changes for three quarterly industrial-company metrics.",
                        "Compare quarterly metrics using accession vintages selected by the caller.",
                        1,
                    )
            tmp = dest.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"request_id": req["request_id"], "response": answer})
            )
            tmp.replace(dest)
            count += 1
        if not count:
            print(p.stdout, file=sys.stderr)
            return 1
    raise RuntimeError("bounded replay iteration limit reached")


if __name__ == "__main__":
    raise SystemExit(main())
