"""Control-plane boundary checks using disposable source and state directories."""

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from textwrap import dedent
from types import SimpleNamespace

from factory import path_ok, prepare, validate_files
from isolation import verify


class Ownership(unittest.TestCase):
    def test_output_paths_and_exact_ownership(self):
        bad_paths = (
            "../x.py",
            "aegis/../../x.py",
            "/tmp/x.py",
            ".git/config",
            "aegis/.cache/x.py",
            "aegis//x.py",
        )
        for path in bad_paths:
            with self.subTest(path=path):
                self.assertFalse(path_ok(path))
                with self.assertRaises(ValueError):
                    validate_files({"files": {path: "pass\n"}}, [path])
        with self.assertRaises(ValueError):
            validate_files(
                {"files": {"tests/foreign.py": "pass\n"}}, ["aegis/owned.py"]
            )

    def test_baseline_test_file_cannot_be_a_qa_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            repo = home / "repo"
            original = repo / "tests" / "test_locked.py"
            original.parent.mkdir(parents=True)
            original.write_text("def test_guard():\n    assert 1\n", encoding="utf-8")

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", str(repo), *args],
                    stderr=subprocess.DEVNULL,
                    text=True,
                ).strip()

            git("init", "-q")
            git("add", "tests/test_locked.py")
            git(
                "-c",
                "user.name=Factory Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "acceptance baseline",
            )
            plan = {"base": git("rev-parse", "HEAD"), "tasks": []}
            depends = {
                "research": [],
                "build": [],
                "test": [],
                "integrate": ["build", "test", "research"],
                "review": ["integrate", "research"],
                "release": ["review", "integrate", "test", "research"],
            }
            for role, needs in depends.items():
                plan["tasks"].append(
                    {
                        "id": role,
                        "role": role,
                        "depends_on": needs,
                        "owns": ["tests/test_locked.py"]
                        if role == "test"
                        else ["aegis/demo.py"],
                    }
                )
            file = home / "plan.json"
            file.write_text(json.dumps(plan), encoding="utf-8")
            args = SimpleNamespace(repo=repo, state=home / "state", plan=file)
            with self.assertRaisesRegex(ValueError, "baseline tests|QA may only add"):
                prepare(args)
            self.assertEqual(git("status", "--porcelain"), "")


@unittest.skipUnless(
    platform.system() == "Linux" and shutil.which("bwrap") and shutil.which("prlimit"),
    "requires Linux with bubblewrap and prlimit",
)
class LinuxVerification(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.snapshot = self.root / "source"
        self.snapshot.mkdir()
        self.mark = self.snapshot / "mark.txt"
        self.mark.write_text("original", encoding="utf-8")
        try:
            self.check(["-c", "pass"], 5)
        except RuntimeError as exc:
            why = str(exc).lower()
            if "bwrap:" in why and any(
                word in why for word in ("namespace", "operation not permitted")
            ):
                self.skipTest("kernel does not permit bubblewrap namespaces")
            raise

    def check(self, args, timeout):
        return verify(
            self.snapshot,
            [args],
            backend="bwrap",
            python=Path(os.path.abspath(sys.executable)),
            image=None,
            timeout=timeout,
        )

    def test_source_read_only_host_sentinel_hidden_and_socket_denied(self):
        host_sentinel = self.root / "host-only.txt"
        host_sentinel.write_text("outside the source snapshot", encoding="utf-8")
        probe = dedent("""
            import errno
            import socket
            import sys
            from pathlib import Path

            src = Path('mark.txt')
            assert src.read_text() == 'original'
            assert not Path(sys.argv[1]).exists()
            try:
                src.write_text('changed')
            except OSError as exc:
                assert exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM)
            else:
                raise AssertionError('source writable')
            try:
                sock = socket.socket()
            except PermissionError:
                pass
            else:
                sock.close()
                raise AssertionError('socket creation unexpectedly permitted')
        """)
        self.assertEqual(
            self.check(["-c", probe, str(host_sentinel)], 5)[0]["exit_code"], 0
        )
        self.assertEqual(self.mark.read_text(), "original")
        self.assertEqual(host_sentinel.read_text(), "outside the source snapshot")

    def test_timeout_returns_promptly_and_source_remains_unchanged(self):
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            self.check(["-c", "import time; time.sleep(30)"], 1)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(self.mark.read_text(), "original")
