"""Run disjoint, independent AegisQuant tickets against one immutable Git base."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import itertools
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic(path: Path, obj: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


@dataclass(frozen=True)
class Ticket:
    name: str
    path: Path
    digest: str
    base: str
    writes: frozenset[str]
    reads: frozenset[str]
    release_id: str
    plan: dict
    contract: str
    sources: Any


def clean_path(path: str) -> bool:
    return (
        isinstance(path, str)
        and bool(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./-]*", path))
        and all(part and not part.startswith(".") for part in path.split("/"))
    )


def _overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def validate_plans(paths: list[Path]) -> list[Ticket]:
    if not 1 <= len(paths) <= 64:
        raise ValueError("select 1–64 tickets")
    tickets = []
    for path in paths:
        raw = path.read_bytes()
        data = json.loads(raw)
        name = data["ticket"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", name):
            raise ValueError(f"invalid ticket ID {name!r}")
        if any(
            data.get(key)
            for key in (
                "depends_on",
                "depends_on_tickets",
                "requires_tickets",
                "ticket_dependencies",
            )
        ):
            raise ValueError(
                f"{name}: code-dependent tickets need the reviewed predecessor incorporated into a new pinned base"
            )
        if not re.fullmatch("[0-9a-f]{40}", data["base"]):
            raise ValueError(f"{name}: base must be a full commit SHA")
        tasks = data["tasks"]
        roles = {t["role"]: t for t in tasks}
        if len(tasks) != 6 or set(roles) != {
            "research",
            "build",
            "test",
            "integrate",
            "review",
            "release",
        }:
            raise ValueError(f"{name}: expected six distinct factory roles")
        writes = [p for r in ("build", "test") for p in roles[r]["owns"]]
        reads = [r["path"] for r in data["reads"]]
        reads.extend(
            selector.split("::", 1)[0]
            for selector in roles["test"].get("existing_tests", [])
        )
        if not all(clean_path(p) for p in writes + reads) or len(set(writes)) != len(
            writes
        ):
            raise ValueError(f"{name}: invalid or conflicting ownership/reads")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", roles["release"]["id"]):
            raise ValueError(f"{name}: invalid release task ID")
        if not all(clean_path(data[key]) for key in ("contract", "sources")):
            raise ValueError(
                f"{name}: contract and sources must be paths relative to the plan"
            )
        tickets.append(
            Ticket(
                name,
                path.resolve(),
                sha(raw),
                data["base"],
                frozenset(writes),
                frozenset(reads),
                roles["release"]["id"],
                data,
                (path.parent / data["contract"]).read_text(encoding="utf-8"),
                json.loads((path.parent / data["sources"]).read_bytes()),
            )
        )
    if len({t.name.casefold() for t in tickets}) != len(tickets):
        raise ValueError(
            "ticket IDs must be unique, including on a case-insensitive filesystem"
        )
    if len({t.base for t in tickets}) != 1:
        raise ValueError("all tickets in a campaign must use the same immutable base")
    for a, b in itertools.combinations(tickets, 2):
        for left, right in ((a, b), (b, a)):
            for written in sorted(left.writes):
                for used in sorted(right.writes | right.reads):
                    if _overlap(written.casefold(), used.casefold()):
                        raise ValueError(
                            f"{left.name} writes {written}; {right.name} reads or writes {used}. Run these on successive reviewed bases."
                        )
    return tickets


@contextmanager
def campaign_lock(state: Path):
    state.mkdir(mode=0o700, exist_ok=True, parents=True)
    with (state / "campaign.lock").open("a+b") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("another coordinator owns this campaign") from exc
        # A child retains this descriptor. If the coordinator is abruptly killed,
        # a replacement cannot dispatch against the same campaign while it runs.
        yield f.fileno()


def response_stamp(folder: Path) -> tuple:
    items = []
    for p in sorted(folder.glob("*/*.json")):
        if not p.name.endswith(".request.json"):
            with suppress(FileNotFoundError):
                st = p.stat()
                items.append((str(p), st.st_mtime_ns, st.st_size, st.st_ino))
    return tuple(items)


def event(state: Path, phase: str, ticket: str = "", detail: str = "") -> None:
    with (state / "campaign-events.jsonl").open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {"at": time.time(), "event": phase, "ticket": ticket, "detail": detail}
            )
            + "\n"
        )


def certify(ticket: Ticket, child: Path, summary: dict) -> dict:
    n = summary["attempts"][ticket.release_id]
    if type(n) is not int or not 1 <= n <= 12:
        raise ValueError("invalid release attempt")
    folder = child / "artifacts" / ticket.release_id / str(n)
    result = (folder / "result.json").read_bytes()
    with closing(
        sqlite3.connect((child / "run.db").as_uri() + "?mode=ro", uri=True)
    ) as db:
        row = db.execute(
            "SELECT status,attempts,result_sha256 FROM tasks WHERE id=?",
            (ticket.release_id,),
        ).fetchone()
    if row != ("passed", n, sha(result)):
        raise ValueError("release result differs from committed child ledger")
    receipt = json.loads(result)
    patch = folder / "candidate.patch"
    if (
        receipt["status"] != "ready_for_human_review"
        or receipt["base"] != ticket.base
        or sha(patch.read_bytes()) != receipt["patch_sha256"]
    ):
        raise ValueError("release receipt, candidate patch or base failed verification")
    return {
        "ticket": ticket.name,
        "base": ticket.base,
        "candidate_sha256": receipt["candidate_sha256"],
        "patch_sha256": receipt["patch_sha256"],
        "patch": str(patch),
        "receipt": str(folder / "result.json"),
    }


def command(args, ticket: Ticket, child: Path, folder: Path, script: Path) -> list[str]:
    argv = [
        sys.executable,
        str(script),
        "--repo",
        str(args.repo),
        "--state",
        str(child),
        "--plan",
        str(child / "spec" / "plan.json"),
        "--exchange",
        str(folder),
        "--jobs",
        str(args.jobs),
        "--provider",
        args.provider,
        "--backend",
        args.backend,
        "--python",
        str(args.python),
        "--timeout",
        str(args.timeout),
        "--model-timeout",
        str(args.model_timeout),
        "--endpoint",
        args.endpoint,
    ]
    for flag, value in (("--model", args.model), ("--image", args.image)):
        if value:
            argv.extend([flag, value])
    return argv


def _kill_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def _ticket_summary(
    ticket: Ticket, folder: Path, out: Path, err: Path, code: int
) -> dict:
    if code not in (0, 2):
        return {
            "status": "failed",
            "exit_code": code,
            "diagnostic": (
                err.read_text(errors="replace") or out.read_text(errors="replace")
            )[-4000:],
        }
    try:
        payload = json.loads(out.read_text(encoding="utf-8"))
        if code == 0 and payload["status"] == "passed":
            return {
                "status": "ready_for_human_review",
                "candidate": certify(ticket, folder, payload),
            }
        if code == 2 and payload.get("waiting"):
            return {"status": "waiting", "waiting": payload["waiting"]}
        if code == 2 and payload.get("paused"):
            return {"status": "paused"}
        return {
            "status": "failed",
            "diagnostic": "exit status disagrees with child summary",
        }
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
        return {"status": "failed", "diagnostic": f"could not certify ticket: {exc}"}


def execute(args, *, child_script: Path = HERE / "factory.py") -> dict:
    tickets = validate_plans(args.plans)
    state = args.state.resolve()
    repo = args.repo.resolve()
    exchange = (args.exchange or state / "exchange").resolve()
    if state.is_relative_to(repo) or exchange.is_relative_to(repo):
        raise ValueError(
            "campaign state and worker exchanges must be outside the target repository"
        )
    if not (
        1 <= args.max_tickets <= 8
        and 1 <= args.jobs <= 32
        and args.max_tickets * args.jobs <= 32
    ):
        raise ValueError(
            "max-tickets must be 1–8, jobs 1–32, with at most 32 total worker slots"
        )
    if not (
        1 <= args.deadline <= 86400
        and 1 <= args.timeout <= 1800
        and 1 <= args.model_timeout <= 1800
    ):
        raise ValueError(
            "deadline must be 1–86400 seconds; verification/model timeouts 1–1800"
        )
    args.repo, args.python = repo, args.python.absolute()
    by_name = {t.name: t for t in tickets}
    identity = {
        "campaign_version": 1,
        "repo": str(repo),
        "base": tickets[0].base,
        "plans": {
            t.name: {
                "plan": t.digest,
                "contract": sha(t.contract.encode()),
                "sources": sha(json.dumps(t.sources, sort_keys=True).encode()),
            }
            for t in tickets
        },
        "max_tickets": args.max_tickets,
        "jobs": args.jobs,
        "provider": args.provider,
        "model": args.model,
        "exchange": str(exchange),
        "endpoint": args.endpoint,
        "backend": args.backend,
        "image": args.image,
        "python": str(args.python),
        "timeout": args.timeout,
        "model_timeout": args.model_timeout,
    }
    with campaign_lock(state) as lock_fd:
        manifest = state / "campaign-manifest.json"
        if manifest.exists() and json.loads(manifest.read_text()) != identity:
            raise ValueError("campaign manifest changed; choose a fresh campaign state")
        atomic(manifest, identity)
        if not (state / "STOP").exists():
            for t in tickets:
                marker = state / "tickets" / t.name / "STOP"
                with suppress(FileNotFoundError):
                    if marker.read_text() == "campaign pause\n":
                        marker.unlink()
        results = {t.name: {"status": "pending"} for t in tickets}
        running = {}
        stamps = {}
        stop_files = []

        def signal_stops():
            for name in running:
                marker = state / "tickets" / name / "STOP"
                try:
                    with marker.open("x") as f:
                        f.write("campaign pause\n")
                except FileExistsError:
                    continue
                stop_files.append(marker)

        end = time.monotonic() + args.deadline
        reason = ""
        drain_until = None
        event(
            state,
            "started",
            detail=f"{args.max_tickets} tickets x {args.jobs} worker slots",
        )

        def report():
            queued = [r["candidate"] for r in results.values() if "candidate" in r]
            status = (
                "ready_for_human_review"
                if len(queued) == len(tickets)
                else reason
                or (
                    "failed"
                    if any(r["status"] == "failed" for r in results.values())
                    else "waiting"
                )
            )
            summary = {
                "status": status,
                "tickets": results,
                "review_queue": queued,
                "max_tickets": args.max_tickets,
                "worker_slots": args.max_tickets * args.jobs,
            }
            atomic(state / "campaign-report.json", summary)
            return summary

        try:
            while True:
                if not reason and (
                    (state / "STOP").exists() or time.monotonic() >= end
                ):
                    reason = "paused" if (state / "STOP").exists() else "deadline"
                    event(state, reason)
                    # Verifiers observe their ticket marker and clean up nested process groups
                    # and containers. Allow Docker's bounded 12-second cleanup before a hard stop.
                    drain_until = time.monotonic() + 15
                    signal_stops()
                for name, (proc, out, err) in list(running.items()):
                    if (
                        reason
                        and drain_until is not None
                        and time.monotonic() >= drain_until
                    ):
                        _kill_group(proc)
                    code = proc.poll()
                    if code is not None:
                        results[name] = _ticket_summary(
                            by_name[name], state / "tickets" / name, out, err, code
                        )
                        running.pop(name)
                        event(state, results[name]["status"], name)
                        report()
                if reason and not running:
                    return report()
                for t in tickets:
                    if reason or len(running) >= args.max_tickets:
                        break
                    status = results[t.name]["status"]
                    folder = exchange / t.name
                    if status == "waiting" and args.watch:
                        current = response_stamp(folder)
                        if stamps.get(t.name) == current:
                            continue
                    elif status != "pending":
                        continue
                    else:
                        current = response_stamp(folder)
                    child = state / "tickets" / t.name
                    child.mkdir(mode=0o700, parents=True, exist_ok=True)
                    spec = child / "spec"
                    spec.mkdir(exist_ok=True)
                    (spec / "contract.md").write_text(t.contract, encoding="utf-8")
                    atomic(spec / "sources.json", t.sources)
                    atomic(
                        spec / "plan.json",
                        {
                            **t.plan,
                            "contract": "contract.md",
                            "sources": "sources.json",
                        },
                    )
                    out, err = child / "campaign.stdout", child / "campaign.stderr"
                    stamps[t.name] = current
                    with out.open("w") as output, err.open("w") as errors:
                        process = subprocess.Popen(
                            command(args, t, child, folder, child_script),
                            stdin=subprocess.DEVNULL,
                            stdout=output,
                            stderr=errors,
                            start_new_session=True,
                            pass_fds=(lock_fd,),
                            env={
                                **os.environ,
                                "AQ_FACTORY_STOP_FILE": str(child / "STOP"),
                            },
                        )
                    running[t.name] = (process, out, err)
                    results[t.name] = {"status": "running"}
                    event(state, "dispatched", t.name)
                if not running and (
                    not args.watch
                    or not any(v["status"] == "waiting" for v in results.values())
                ):
                    return report()
                time.sleep(0.15)
        finally:
            if running:
                signal_stops()
                grace = time.monotonic() + 15
                while (
                    any(p.poll() is None for p, _, _ in running.values())
                    and time.monotonic() < grace
                ):
                    time.sleep(0.1)
            for proc, _, _ in running.values():
                _kill_group(proc)
            for marker in stop_files:
                with suppress(FileNotFoundError):
                    if marker.read_text() == "campaign pause\n":
                        marker.unlink()


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--plans", type=Path, nargs="+", required=True)
    p.add_argument("--max-tickets", type=int, default=2)
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument(
        "--exchange", type=Path, help="each ticket gets its own subdirectory"
    )
    p.add_argument(
        "--watch",
        action="store_true",
        help="re-dispatch waiting tickets when an exchange response arrives",
    )
    p.add_argument(
        "--deadline",
        type=float,
        default=900,
        help="seconds before stopping further claims and draining active bounded checks",
    )
    p.add_argument("--timeout", type=int, default=240)
    p.add_argument("--model-timeout", type=float, default=115)
    p.add_argument("--provider", choices=["exchange", "ollama"], default="exchange")
    p.add_argument("--model")
    p.add_argument("--endpoint", default="http://127.0.0.1:11434")
    p.add_argument(
        "--backend",
        choices=["bwrap", "docker"],
        default="bwrap" if sys.platform == "linux" else "docker",
    )
    p.add_argument("--image")
    p.add_argument("--python", type=Path, default=Path(sys.executable))
    return p


def main():
    p = parser()
    args = p.parse_args()
    try:
        result = execute(args)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        p.exit(1, f"campaign: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return (
        0
        if result["status"] == "ready_for_human_review"
        else 1
        if result["status"] == "failed"
        else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
