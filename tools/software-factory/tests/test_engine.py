import json
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import TestCase, main

from factory_engine import PermanentFailure, WaitingForWorker, run


def spec(*pairs, limit=2):
    return {
        "tasks": [{"id": k, "depends_on": d, "max_attempts": limit} for k, d in pairs]
    }


class Scheduler(TestCase):
    def setUp(self):
        self.tm = tempfile.TemporaryDirectory()
        self.state = Path(self.tm.name)

    def tearDown(self):
        self.tm.cleanup()

    def test_dag_concurrent_retry_resume_integrity(self):
        barrier = threading.Barrier(2)
        history = []
        p = spec(("build", []), ("test_design", []), ("gate", ["build", "test_design"]))

        def worker(t, a, e, folder):
            history.append((t["id"], a, e))
            if t["id"] in {"build", "test_design"} and a == 1:
                barrier.wait(timeout=5)
            if t["id"] == "build" and a == 1:
                raise TimeoutError("timed out")
            if t["id"] == "gate":
                self.assertTrue((self.state / "artifacts/build/2/result.json").exists())
            return {"candidate": "valid", "id": t["id"]}

        out = run(p, self.state, worker, jobs=2)
        self.assertEqual(out["status"], "passed")
        self.assertEqual(out["attempts"], {"build": 2, "test_design": 1, "gate": 1})
        self.assertIn(("build", 2, "TimeoutError: timed out"), history)
        n = len(history)
        self.assertEqual(run(p, self.state, worker, jobs=1), out)
        self.assertEqual(n, len(history))
        with self.assertRaisesRegex(ValueError, "plan has changed"):
            run(spec(("another", [])), self.state, worker)
        (self.state / "artifacts/gate/1/result.json").write_text("broken")
        with self.assertRaisesRegex(RuntimeError, "modified"):
            run(p, self.state, worker)

    def test_wait_and_resume_same_attempt(self):
        p = spec(("reply", []), ("next", ["reply"]), limit=1)

        def worker(t, a, e, folder):
            if t["id"] == "reply" and not (folder / "reply.txt").exists():
                raise WaitingForWorker("waiting")
            return {}

        for _ in range(2):
            out = run(p, self.state, worker)
            self.assertEqual(out["states"], {"reply": "waiting", "next": "pending"})
            self.assertEqual(out["attempts"], {"reply": 1, "next": 0})
        (self.state / "artifacts/reply/1/reply.txt").write_text("arrived")
        out = run(p, self.state, worker)
        self.assertEqual(out["status"], "passed")
        self.assertEqual(out["attempts"], {"reply": 1, "next": 1})

    def test_halt_and_cascade(self):
        p = spec(("a", []), ("b", ["a"]), ("c", ["b"]), ("d", []))

        def worker(t, *args):
            if t["id"] == "a":
                raise PermanentFailure("out of scope")
            return {}

        (self.state / "STOP").touch()
        s = run(p, self.state, worker)
        self.assertTrue(s["paused"])
        self.assertTrue(all(x == 0 for x in s["attempts"].values()))
        (self.state / "STOP").unlink()
        s = run(p, self.state, worker)
        self.assertEqual(
            s["states"], {"a": "failed", "b": "blocked", "c": "blocked", "d": "passed"}
        )
        self.assertEqual(s["attempts"]["a"], 1)

    def test_crash_recovery(self):
        p = spec(("a", []))
        child_code = "from factory_engine import run; import os,sys,json; from pathlib import Path; run(json.loads(sys.argv[1]),Path(sys.argv[2]),lambda *x:os._exit(19))"
        proc = subprocess.run(
            [sys.executable, "-c", child_code, json.dumps(p), str(self.state)],
            cwd=Path(__file__).resolve().parents[1],
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 19)
        out = run(p, self.state, lambda t, a, e, d: {"previous": e})
        self.assertEqual(out["status"], "passed")
        self.assertEqual(out["attempts"]["a"], 2)
        self.assertIn(
            "interrupted", (self.state / "artifacts/a/2/result.json").read_text()
        )

    def test_competing_coordinators(self):
        p = spec(("a", []))
        entered = threading.Event()
        release = threading.Event()

        def worker(*args):
            entered.set()
            release.wait(timeout=5)
            return {}

        with ThreadPoolExecutor(max_workers=1) as x:
            fut = x.submit(run, p, self.state, worker)
            self.assertTrue(entered.wait(timeout=5))
            with self.assertRaisesRegex(RuntimeError, "already owns"):
                run(p, self.state, worker)
            release.set()
            self.assertEqual(fut.result()["status"], "passed")

    def test_invalid_manifests(self):
        for p in [
            spec(("a", ["a"])),
            spec(("a", ["b"])),
            spec(("../x", [])),
            spec(("a", []), ("a", [])),
            spec(("x", []), limit=0),
        ]:
            with self.assertRaises(ValueError):
                run(p, self.state, lambda *x: {})

    def test_serialization_failure(self):
        res = run(spec(("abc", [])), self.state, lambda *x: {"x": float("nan")})
        self.assertEqual(res["states"]["abc"], "failed")
        self.assertEqual(res["attempts"]["abc"], 2)
        self.assertFalse(list((self.state / "artifacts").rglob("result.json")))


if __name__ == "__main__":
    main(verbosity=2)
