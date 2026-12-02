"""Regression coverage for single-pass release checks and immutable web receipts."""

import io
import tarfile
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from factory import evaluate


def test_release_reuses_only_checks_for_the_identical_candidate():
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w"):
        pass
    archive = packed.getvalue()
    files = {
        "apps/desk/src/main.tsx": "original\n",
        "apps/desk/tests/view.test.ts": "unit\n",
        "apps/desk/tests/view.spec.ts": "browser\n",
    }
    args = SimpleNamespace(
        profile="web",
        backend="docker",
        image="sha256:" + "a" * 64,
        timeout=30,
        python=None,
    )
    executed = []

    def invoke(argv, *args, **kwargs):
        executed.append(argv[-1])
        return {"exit_code": 0, "output_tail": "", "output_bytes": 0}

    with (
        patch("web_checks._local_docker", return_value=["docker"]),
        patch("web_checks._limited_run", side_effect=invoke),
    ):
        receipt = evaluate(archive, files, args, [], complete=False)
        assert executed == ["typecheck", "unit"]
        executed.clear()
        final = evaluate(archive, files, args, [], complete=True, integration=receipt)
        assert executed == ["build", "browser"]
        assert [r.get("reused_from") for r in final["checks"]] == [
            "integration",
            "integration",
            None,
            None,
        ]
        executed.clear()
        revised = {**files, "apps/desk/src/main.tsx": "revision\n"}
        evaluate(archive, revised, args, [], complete=True, integration=receipt)
        assert executed == ["typecheck", "unit", "build", "browser"]
        executed.clear()
        receipt["checks"][0]["exit_code"] = 1
        with pytest.raises(ValueError, match="invalid integration receipt"):
            evaluate(archive, files, args, [], complete=True, integration=receipt)
        assert not executed

    args.profile = "python"
    scope = ["tests/test_new.py"]
    with patch("factory.verify", return_value=[]) as runner:
        evaluate(archive, {"aegis/new.py": "pass\n"}, args, scope, complete=False)
        assert runner.call_args.args[1][0][-1] == scope[0]
        evaluate(archive, {"aegis/new.py": "pass\n"}, args, scope, complete=True)
        commands = runner.call_args.args[1]
        assert [command[1] for command in commands] == [
            "ruff",
            "ruff",
            "mypy",
            "pytest",
        ]
        assert scope[0] not in commands[-1]
