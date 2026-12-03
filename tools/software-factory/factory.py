"""Local AegisQuant software factory. See README.md for the operating contract."""

from __future__ import annotations

import argparse
import contextlib
import difflib
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import factory_engine as engine
from isolation import verify
from providers import get_response

ROOT = Path(__file__).resolve().parent


def digest(obj):
    return hashlib.sha256(
        json.dumps(
            obj,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(data, encoding="utf-8")
    os.replace(temporary, path)


def path_ok(value):
    return (
        isinstance(value, str)
        and len(value) < 200
        and bool(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", value))
        and all(
            x not in {"", ".", "..", ".git"} and not x.startswith(".")
            for x in value.split("/")
        )
    )


def git(repo, *argv):
    return subprocess.check_output(
        ["git", "-C", str(repo), *argv], stderr=subprocess.PIPE, timeout=60
    )


def focused_python_tests(entries, eligible_files):
    """Resolve operator-selected pytest paths or named cases in sealed test files."""
    if not isinstance(entries, list) or not entries:
        raise ValueError("select at least one Python test path or node")
    for selector in entries:
        if not isinstance(selector, str):
            raise ValueError("invalid Python test selector")
        path, *nodes = selector.split("::")
        if (
            not path_ok(path)
            or not path.startswith("tests/")
            or not re.fullmatch(r"test_[A-Za-z0-9_]+\.py", Path(path).name)
            or path not in eligible_files
            or not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n) for n in nodes)
        ):
            raise ValueError(f"unknown or ineligible Python test: {selector}")
    return list(dict.fromkeys(entries))


def dependency(state, name):
    with contextlib.closing(sqlite3.connect(state / "run.db")) as db:
        row = db.execute(
            "SELECT status,attempts,result_sha256 FROM tasks WHERE id=?", (name,)
        ).fetchone()
    if not row or row[0] != "passed":
        raise RuntimeError(f"missing successful dependency {name}")
    path = state / "artifacts" / name / str(row[1]) / "result.json"
    if hashlib.sha256(path.read_bytes()).hexdigest() != row[2]:
        raise engine.PermanentFailure(f"changed dependency artifact: {name}")
    return load(path)


def validate_files(response, allowed):
    files = response.get("files")
    if not isinstance(files, dict) or set(files) != set(allowed):
        raise ValueError("submission must contain exactly the assigned paths")
    for path, body in files.items():
        if (
            not path_ok(path)
            or not isinstance(body, str)
            or not body.endswith("\n")
            or "\x00" in body
            or len(body.encode()) > 120000
        ):
            raise ValueError(
                f"invalid text file {path!r}; submit complete newline-terminated UTF-8"
            )
        if path.endswith(".py"):
            compile(body, path, "exec", dont_inherit=True)
    return files


def assertions(findings, sources):
    if not isinstance(findings, list) or not findings:
        raise ValueError("supply at least one sourced research finding")
    known = {s["id"]: s for s in sources}
    for f in findings:
        if (
            not isinstance(f, dict)
            or f.get("source_id") not in known
            or not f.get("claim", "").strip()
        ):
            raise ValueError("a finding needs a claim and an approved source ID")
        excerpt = f.get("excerpt", "").strip()
        if len(excerpt) < 8 or excerpt not in known[f["source_id"]]["text"]:
            raise ValueError("source excerpt does not match the frozen evidence")
    return findings


def materialize(archive, tree, files):
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(tree, filter="data")
    patch = []
    for name, body in sorted(files.items()):
        path = tree / name
        if (
            not path_ok(name)
            or path.is_symlink()
            or any(p.is_symlink() for p in path.parents)
        ):
            raise engine.PermanentFailure(f"refusing non-regular destination {name}")
        old = path.read_text() if path.is_file() else ""
        before = "a/" + name if path.is_file() else "/dev/null"
        if old and not old.endswith("\n"):
            raise engine.PermanentFailure(
                "this text overlay requires a newline-terminated preimage"
            )
        patch.extend(
            difflib.unified_diff(
                old.splitlines(True), body.splitlines(True), before, "b/" + name
            )
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return "".join(patch)


def evaluate(archive, files, args, scope, *, complete, integration=None):
    with tempfile.TemporaryDirectory(prefix="candidate-") as name:
        tree = Path(name)
        patch = materialize(archive, tree, files)
        if not patch:
            raise ValueError("candidate is empty")
        if getattr(args, "profile", "python") == "web":
            from web_checks import verify_web

            # dependency() authenticates this integration receipt inside the pinned run.
            previous = None
            if (
                complete
                and integration
                and integration["candidate_sha256"] == digest(files)
            ):
                previous = integration["checks"]
            result = verify_web(
                tree,
                image=args.image,
                timeout=args.timeout,
                complete=complete,
                integration_checks=previous,
            )
            return {
                "files": files,
                "candidate_sha256": digest(files),
                "patch": patch,
                "checks": result,
            }
        tests = [
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-m",
            "not requires_loopback",
        ]
        if complete:
            # Cheap static failures should surface before the full project suite.
            commands = [
                ["-m", "ruff", "check", "--no-cache", "."],
                ["-m", "ruff", "format", "--check", "--no-cache", "."],
                ["-m", "mypy", "--cache-dir=/tmp/mypy-cache", "aegis", "apps"],
                tests,
            ]
        else:
            commands = [[*tests, *scope]]
        result = verify(
            tree,
            commands,
            backend=args.backend,
            python=args.python,
            image=args.image,
            timeout=args.timeout,
        )
        return {
            "files": files,
            "candidate_sha256": digest(files),
            "patch": patch,
            "checks": result,
        }


def prepare(args):
    repo = args.repo.resolve()
    state = args.state.resolve()
    if state == repo or state.is_relative_to(repo):
        raise ValueError("the run state must be outside the reviewed repository")
    plan = load(args.plan)
    profile = plan.get("profile", "python")
    if profile not in {"python", "web"}:
        raise ValueError("unknown verification profile")
    args.profile = profile
    roles = {t["role"]: t for t in plan["tasks"]}
    order = ("research", "build", "test", "integrate", "review", "release")
    if len(plan["tasks"]) != len(order) or set(roles) != set(order):
        raise ValueError(
            "one task per standard lane is required per ticket; use distinct runs for additional tickets"
        )
    for key, required in (
        ("integrate", ("build", "test", "research")),
        ("review", ("integrate", "research")),
        ("release", ("review", "integrate", "test", "research")),
    ):
        if not {roles[k]["id"] for k in required}.issubset(roles[key]["depends_on"]):
            raise ValueError(f"missing required dependencies in {key}")
    for role, prefix in (("test", "tests/"), ("build", ("aegis/", "apps/"))):
        paths = roles[role]["owns"]
        if profile == "web":
            continue
        if role == "test" and paths == [] and roles[role].get("existing_tests"):
            continue
        if (
            not paths
            or len(paths) != len(set(paths))
            or not all(
                path_ok(p) and p.startswith(prefix) and p.endswith(".py") for p in paths
            )
        ):
            raise ValueError(f"invalid ownership for {role}")
    own = set(roles["build"]["owns"])
    qa = set(roles["test"]["owns"])
    if own & qa:
        raise ValueError("conflicting path ownership")
    base = plan["base"]
    if (
        not re.fullmatch(r"[0-9a-f]{40}", base)
        or git(repo, "rev-parse", base + "^{commit}").decode().strip() != base
    ):
        raise ValueError("base must be a full locally available commit SHA")
    # QA agents add new tests; existing mandatory regressions cannot be removed or edited.
    tracked = set(git(repo, "ls-tree", "-r", "--name-only", base).decode().splitlines())
    test_task = roles["test"]
    existing = test_task.get("existing_tests")
    focus = test_task.get("focused_tests")
    if existing is not None:
        if (
            profile != "python"
            or qa
            or not (
                isinstance(test_task.get("reuse_reason"), str)
                and test_task["reuse_reason"].strip()
            )
            or focus is not None
        ):
            raise ValueError(
                "existing_tests needs a Python QA lane with empty ownership and a coverage reason"
            )
        scope = focused_python_tests(existing, tracked)
    elif focus is not None:
        if profile != "python":
            raise ValueError("focused_tests applies to Python tickets")
        scope = focused_python_tests(focus, qa)
    else:
        scope = sorted(qa)
    if profile == "web":
        from web_checks import validate_web_ownership

        validate_web_ownership(roles["build"]["owns"], roles["test"]["owns"], tracked)
        if args.backend != "docker" or not args.image:
            raise ValueError("web tickets require the pinned Docker web verifier image")
    if tracked & qa:
        raise ValueError(
            "QA may only add new tests; existing baseline tests are sealed"
        )
    cfgdir = args.plan.resolve().parent
    contract = (cfgdir / plan["contract"]).read_text()
    sources = load(args.sources or cfgdir / plan["sources"])
    if len(sources) != len({s["id"] for s in sources}):
        raise ValueError("duplicate source IDs")
    research = roles["research"]
    reuse_sources = research.get("reuse_source_ids")
    if reuse_sources is not None and not (
        isinstance(reuse_sources, list)
        and reuse_sources
        and all(
            isinstance(k, str) and k in {s["id"] for s in sources}
            for k in reuse_sources
        )
        and isinstance(research.get("reuse_reason"), str)
        and research["reuse_reason"].strip()
    ):
        raise ValueError("source reuse needs verified IDs in this packet and a reason")
    for item in sources:
        if not item["url"].startswith("https://") or not item["text"].strip():
            raise ValueError("invalid public source")
    inputs = {}
    for spec in plan["reads"]:
        path = spec["path"]
        if not path_ok(path) or path not in tracked:
            raise ValueError(f"invalid context input {path}")
        lines = git(repo, "show", base + ":" + path).decode().splitlines()
        inputs[path] = "\n".join(lines[spec["start"] - 1 : spec["end"]])
    for name in sorted(own & tracked):
        inputs[name] = git(repo, "show", base + ":" + name).decode()
    archive = git(repo, "archive", "--format=tar", base)
    # Separate worktrees contain only the committed source. Never touch the user's index.
    plan["run_identity"] = {
        "base": base,
        "contract": digest(contract),
        "source_pack": digest(sources),
        "input": digest(inputs),
        "provider": args.provider,
        "model": args.model,
        "endpoint": args.endpoint,
        "backend": args.backend,
        "image": args.image,
        "python": str(args.python.absolute()),
        "timeout": args.timeout,
        "model_timeout": args.model_timeout,
        "control_sha256": digest(
            {
                p: (ROOT / p).read_text()
                for p in (
                    "factory.py",
                    "factory_engine.py",
                    "providers.py",
                    "isolation.py",
                )
                + (("web_checks.py",) if profile == "web" else ())
            }
        ),
    }

    def invoke(task, attempt, err, context):
        return get_response(
            args.provider,
            task,
            attempt,
            err,
            context,
            exchange=args.exchange,
            model=args.model,
            endpoint=args.endpoint,
            timeout=args.model_timeout,
        )

    def dep(role):
        return dependency(state, roles[role]["id"])

    def patched_solution(task, attempt, error, files, extra):
        repair = {**roles["build"], "id": task["id"] + "-repair", "role": "build"}
        context = {
            "contract": contract,
            "committed_read_context": {
                path: text for path, text in inputs.items() if path not in files
            },
            "candidate_sha256": digest(files),
            "candidate_files": {path: files[path] for path in repair["owns"]},
            "sealed_test_files": sorted(files.keys() - own),
            "instructions": "Correct the production files only. The independent tests and review rules are sealed.",
            **extra,
        }
        r = invoke(repair, attempt, error, context)
        return {**files, **validate_files(r, roles["build"]["owns"])}

    def worker(task, attempt, error, artifact_dir):
        role = task["role"]
        if role in {"build", "test", "research"}:
            if role == "test" and existing is not None:
                return {
                    "files": {},
                    "coverage": scope,
                    "summary": test_task["reuse_reason"],
                    "mode": "committed_tests",
                }
            if role == "research" and reuse_sources is not None:
                return {
                    "sources": [s for s in sources if s["id"] in reuse_sources],
                    "summary": research["reuse_reason"],
                    "mode": "frozen_evidence",
                }
            ctx = {"contract": contract}
            if role == "research":
                ctx = {
                    "public_question": plan["public_question"],
                    "public_sources": sources,
                }
            else:
                ctx["committed_read_context"] = inputs
            answer = invoke(task, attempt, error, ctx)
            if role == "research":
                assertions(answer.get("findings"), sources)
            else:
                validate_files(answer, task["owns"])
            return answer
        if role == "integrate":
            files = {**dep("build")["files"], **dep("test")["files"]}
            if attempt > 1 and error:
                files = patched_solution(
                    task, attempt, error, files, {"independent_tests": scope}
                )
            return evaluate(archive, files, args, scope, complete=False)
        candidate = dep("integrate")
        ctx = {
            "contract": contract,
            "base": base,
            "candidate_sha256": candidate["candidate_sha256"],
            "patch": candidate["patch"],
            "files_changed": sorted(candidate["files"]),
            "checks": candidate["checks"],
            "research": dep("research"),
            "committed_read_context": {
                path: text
                for path, text in inputs.items()
                if path not in candidate["files"]
            },
        }
        if role == "review":
            ans = invoke(task, attempt, error, ctx)
            return {**ans, "reviewed_sha256": ctx["candidate_sha256"]}
        review = dep("review")
        if review["reviewed_sha256"] != candidate["candidate_sha256"]:
            raise engine.PermanentFailure("review digest does not match candidate")
        files = candidate["files"]
        # A rejected review or a red full suite routes to development and then an independent
        # review of the newly tested bytes. The finite task budget bounds revision passes.
        revise = review["decision"] == "reject" or (attempt > 1 and bool(error))
        if revise:
            files = patched_solution(task, attempt, error, files, {"review": review})
        check_cache = artifact_dir / "verified-candidate.json"
        if check_cache.exists():
            cached = load(check_cache)
            if digest(cached.get("report")) != cached.get("report_sha256") or cached[
                "report"
            ].get("candidate_sha256") != digest(files):
                raise engine.PermanentFailure("changed verification checkpoint")
            checked = cached["report"]
        else:
            checked = evaluate(
                archive, files, args, scope, complete=True, integration=candidate
            )
            write(
                check_cache,
                json.dumps({"report": checked, "report_sha256": digest(checked)}),
            )
        if revise:
            examiner = {
                **roles["review"],
                "id": task["id"] + "-recheck",
                "role": "review",
            }
            newctx = {
                **ctx,
                "candidate_sha256": checked["candidate_sha256"],
                "patch": checked["patch"],
                "files_changed": sorted(files),
                "checks": checked["checks"],
                "prior_review": review,
            }
            response = invoke(examiner, attempt, "", newctx)
            if response["decision"] != "approve":
                raise ValueError(
                    "independent reviewer requested further changes: "
                    + str(response["reasons"])
                )
            review = {**response, "reviewed_sha256": checked["candidate_sha256"]}
        write(artifact_dir / "candidate.patch", checked["patch"])
        return {
            "status": "ready_for_human_review",
            "base": base,
            "candidate_sha256": checked["candidate_sha256"],
            "patch_sha256": hashlib.sha256(checked["patch"].encode()).hexdigest(),
            "checks": checked["checks"],
            "review": review,
            "research": dep("research"),
            "files_changed": sorted(files),
        }

    return plan, worker


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--state", required=True, type=Path)
    ap.add_argument("--plan", type=Path, default=ROOT / "starter.plan.json")
    ap.add_argument(
        "--sources", type=Path, help="frozen replacement public source packet"
    )
    ap.add_argument("--provider", choices=["exchange", "ollama"], default="exchange")
    ap.add_argument("--exchange", type=Path)
    ap.add_argument("--model", help="already installed local Ollama model")
    ap.add_argument("--endpoint", default="http://127.0.0.1:11434")
    ap.add_argument(
        "--backend",
        choices=["bwrap", "docker"],
        default="bwrap" if sys.platform == "linux" else "docker",
    )
    ap.add_argument(
        "--python",
        type=Path,
        default=Path(sys.executable),
        help="trusted environment containing the locked project and development dependencies",
    )
    ap.add_argument("--image", help="prebuilt local Docker image sha256 ID")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument(
        "--timeout", type=int, default=240, help="seconds per verification command"
    )
    ap.add_argument("--model-timeout", type=float, default=115)
    args = ap.parse_args()
    if args.exchange is None:
        args.exchange = args.state / "exchange"
    if (
        args.exchange.resolve() == args.repo.resolve()
        or args.exchange.resolve().is_relative_to(args.repo.resolve())
    ):
        ap.error("worker exchange must be outside the reviewed repository")
    try:
        plan, worker = prepare(args)
        result = engine.run(plan, args.state, worker, jobs=args.jobs)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        ap.exit(1, f"factory: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] != "passed":
        return 2 if result.get("waiting") or result.get("paused") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
