"""Durable DAG scheduling for isolated, bounded software-factory workers."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

Task = dict[str, Any]
Worker = Callable[[Task, int, str, Path], dict[str, Any]]
TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}\Z")


class PermanentFailure(RuntimeError):
    """A worker may reject a job that cannot benefit from retrying unchanged."""


class WaitingForWorker(RuntimeError):
    """A submitted request is waiting for an outside reply; preserve its attempt."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _encoded(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode()


def _valid_count(value: Any, minimum: int, maximum: int) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _validate(plan: Task, jobs: int) -> dict[str, Task]:
    if not _valid_count(jobs, 1, 32):
        raise ValueError("jobs must be an integer from 1 to 32")
    items = plan.get("tasks")
    if not isinstance(items, list) or not 1 <= len(items) <= 512:
        raise ValueError("plan.tasks must contain between 1 and 512 jobs")
    tasks = {}
    for task in items:
        if not isinstance(task, dict):
            raise TypeError("each task must be an object")
        identifier = task.get("id")
        if (
            not isinstance(identifier, str)
            or not TASK_ID.fullmatch(identifier)
            or identifier in tasks
        ):
            raise ValueError(f"invalid or duplicate task id: {identifier!r}")
        dependencies = task.get("depends_on", [])
        if (
            not isinstance(dependencies, list)
            or not all(isinstance(dep, str) for dep in dependencies)
            or len(dependencies) != len(set(dependencies))
        ):
            raise ValueError(
                f"{identifier}: depends_on must be a list of unique task IDs"
            )
        if not _valid_count(task.get("max_attempts", 2), 1, 12):
            raise ValueError(
                f"{identifier}: max_attempts must be an integer from 1 to 12"
            )
        tasks[identifier] = task
    remaining = {name: set(task.get("depends_on", [])) for name, task in tasks.items()}
    for name, deps in remaining.items():
        if deps - tasks.keys():
            raise ValueError(
                f"{name}: unknown dependencies: {sorted(deps - tasks.keys())}"
            )
    while remaining:
        ready = {name for name, deps in remaining.items() if not deps}
        if not ready:
            raise ValueError(f"dependency cycle among {sorted(remaining)}")
        remaining = {
            name: deps - ready for name, deps in remaining.items() if name not in ready
        }
    return tasks


@contextmanager
def _lock(state_dir: Path) -> Iterator[None]:
    with (state_dir / "coordinator.lock").open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(
                "a coordinator already owns this state directory"
            ) from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _event(
    db: sqlite3.Connection, name: str, attempt: int, event: str, detail: str = ""
) -> None:
    db.execute(
        "INSERT INTO events(at,task_id,attempt,event,detail) VALUES (?,?,?,?,?)",
        (_now(), name, attempt, event, detail),
    )


def _initialize(db: sqlite3.Connection, tasks: dict[str, Task], digest: str) -> None:
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',wait_reason TEXT NOT NULL DEFAULT '',result_sha256 TEXT);
        CREATE TABLE IF NOT EXISTS attempts (
            task_id TEXT NOT NULL,attempt INTEGER NOT NULL,started_at TEXT NOT NULL,finished_at TEXT,
            status TEXT NOT NULL,error TEXT NOT NULL DEFAULT '', PRIMARY KEY(task_id,attempt));
        CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY, at TEXT NOT NULL,task_id TEXT NOT NULL,attempt INTEGER NOT NULL,
            event TEXT NOT NULL,detail TEXT NOT NULL);
    """)
    old = db.execute(
        "SELECT value FROM metadata WHERE key='manifest_sha256'"
    ).fetchone()
    if old:
        if old[0] != digest:
            raise ValueError(
                "plan has changed since this run started; choose a new state directory"
            )
        return
    with db:
        db.execute("INSERT INTO metadata VALUES('manifest_sha256', ?)", (digest,))
        db.executemany(
            "INSERT INTO tasks(id,status) VALUES(?,'pending')",
            ((name,) for name in tasks),
        )


def _fail(
    db: sqlite3.Connection,
    task: Task,
    attempt: int,
    error: str,
    permanent: bool = False,
) -> None:
    terminal = permanent or attempt >= task.get("max_attempts", 2)
    status = "failed" if terminal else "pending"
    with db:
        db.execute(
            "UPDATE tasks SET status=?,last_error=?,wait_reason='' WHERE id=?",
            (status, error, task["id"]),
        )
        db.execute(
            "UPDATE attempts SET finished_at=?,status='failed',error=? WHERE task_id=? AND attempt=?",
            (_now(), error, task["id"], attempt),
        )
        _event(
            db, task["id"], attempt, "failed" if terminal else "retry_scheduled", error
        )


def _recover(db: sqlite3.Connection, tasks: dict[str, Task], state: Path) -> None:
    for row in db.execute(
        "SELECT * FROM tasks WHERE status IN ('running','passed')"
    ).fetchall():
        name, number = row["id"], row["attempts"]
        if row["status"] == "running":
            _fail(
                db,
                tasks[name],
                number,
                "Coordinator interrupted before recording this attempt's result.",
            )
            continue
        path = state / "artifacts" / name / str(number) / "result.json"
        if (
            not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != row["result_sha256"]
        ):
            raise RuntimeError(
                f"committed result missing or modified for {name}; restore the run or start fresh"
            )


def _claim(db: sqlite3.Connection, row: sqlite3.Row) -> int:
    waiting = row["status"] == "waiting"
    number = row["attempts"] if waiting else row["attempts"] + 1
    name = row["id"]
    with db:
        db.execute(
            "UPDATE tasks SET status='running',attempts=?,wait_reason='' WHERE id=?",
            (number, name),
        )
        if waiting:
            db.execute(
                "UPDATE attempts SET status='running' WHERE task_id=? AND attempt=?",
                (name, number),
            )
        else:
            db.execute(
                "INSERT INTO attempts(task_id,attempt,started_at,status) VALUES(?,?,?,'running')",
                (name, number, _now()),
            )
        _event(db, name, number, "poll_reply" if waiting else "started")
    return number


def _run_worker(
    worker: Worker, task: Task, number: int, previous: str, folder: Path
) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    result = worker(task, number, previous, folder)
    if not isinstance(result, dict):
        raise TypeError("worker must return a JSON object")
    payload = _encoded(result) + b"\n"
    # Only the result file is authoritative. Interrupted attempts never become passed from stray files.
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, folder / "result.json")
        descriptor = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)
    return hashlib.sha256(payload).hexdigest()


def _schedule(
    db: sqlite3.Connection,
    tasks: dict[str, Task],
    state: Path,
    worker: Worker,
    jobs: int,
) -> None:
    futures: dict[Future[str], tuple[str, int]] = {}
    polled = set()
    with ThreadPoolExecutor(max_workers=jobs, thread_name_prefix="factory") as pool:
        while True:
            rows = {row["id"]: row for row in db.execute("SELECT * FROM tasks")}
            changed = False
            for name, task in tasks.items():
                row = rows[name]
                if row["status"] not in {"pending", "waiting"}:
                    continue
                dependencies = task.get("depends_on", [])
                stopped = [
                    dep
                    for dep in dependencies
                    if rows[dep]["status"] in {"failed", "blocked"}
                ]
                if stopped:
                    detail = "Upstream stopped: " + ", ".join(stopped)
                    with db:
                        db.execute(
                            "UPDATE tasks SET status='blocked',last_error=? WHERE id=?",
                            (detail, name),
                        )
                        _event(db, name, row["attempts"], "blocked", detail)
                    changed = True
                    continue
                if (
                    name in polled
                    or len(futures) >= jobs
                    or (state / "STOP").exists()
                    or any(rows[dep]["status"] != "passed" for dep in dependencies)
                ):
                    continue
                number = _claim(db, row)
                folder = state / "artifacts" / name / str(number)
                future = pool.submit(
                    _run_worker, worker, task, number, row["last_error"], folder
                )
                futures[future] = (name, number)
            if not futures:
                if changed:
                    continue
                return
            done, _ = wait(futures, return_when=FIRST_COMPLETED)
            for future in done:
                name, number = futures.pop(future)
                try:
                    digest = future.result()
                except WaitingForWorker as exc:
                    polled.add(name)
                    reason = str(exc)[:4000]
                    with db:
                        db.execute(
                            "UPDATE tasks SET status='waiting',wait_reason=? WHERE id=?",
                            (reason, name),
                        )
                        db.execute(
                            "UPDATE attempts SET status='waiting' WHERE task_id=? AND attempt=?",
                            (name, number),
                        )
                        _event(db, name, number, "waiting", reason)
                except Exception as exc:  # noqa: BLE001 -- the coordinator records arbitrary worker failures.
                    detail = f"{type(exc).__name__}: {exc}"[:4000]
                    _fail(
                        db,
                        tasks[name],
                        number,
                        detail,
                        isinstance(exc, PermanentFailure),
                    )
                else:
                    with db:
                        db.execute(
                            "UPDATE tasks SET status='passed',result_sha256=?,last_error='' WHERE id=?",
                            (digest, name),
                        )
                        db.execute(
                            "UPDATE attempts SET finished_at=?,status='passed',error='' WHERE task_id=? AND attempt=?",
                            (_now(), name, number),
                        )
                        _event(db, name, number, "passed", digest)


def run(plan: Task, state_dir: Path, worker: Worker, *, jobs: int = 3) -> Task:
    """Run a plan or resume one. Only the coordinator writes orchestration state.

    Callbacks must bound network/subprocess work and raise on failed checks. The
    scheduler never treats a failed callback as success or interrupts a live write.
    Touch STOP in state_dir to pause new claims. Remove STOP to continue the run.
    """
    tasks = _validate(plan, jobs)
    digest = hashlib.sha256(_encoded(plan)).hexdigest()
    state = Path(state_dir).resolve()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _lock(state), closing(sqlite3.connect(state / "run.db")) as db:
        db.row_factory = sqlite3.Row
        _initialize(db, tasks, digest)
        _recover(db, tasks, state)
        _schedule(db, tasks, state, worker, jobs)
        rows = list(db.execute("SELECT * FROM tasks ORDER BY id"))
        states = {r["id"]: r["status"] for r in rows}
        return {
            "status": "passed"
            if all(s == "passed" for s in states.values())
            else "blocked",
            "tasks": {
                n: s if s in {"failed", "passed"} else "blocked"
                for n, s in states.items()
            },
            "states": states,
            "attempts": {r["id"]: r["attempts"] for r in rows},
            "errors": {r["id"]: r["last_error"] for r in rows if r["last_error"]},
            "waiting": {
                r["id"]: r["wait_reason"] for r in rows if r["status"] == "waiting"
            },
            "paused": (state / "STOP").exists(),
            "manifest_sha256": digest,
        }
