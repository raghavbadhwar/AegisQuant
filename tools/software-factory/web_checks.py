"""Optional offline front-end gates. Requires a reviewed, locally built OCI image."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from isolation import _limited_run

PART = r"[A-Za-z0-9_-][A-Za-z0-9_.-]*"
BUILD = re.compile(rf"apps/desk/src/(?:{PART}/)*{PART}\.(?:tsx?|css)")
TEST = re.compile(rf"apps/desk/tests/(?:{PART}/)*{PART}\.(?:spec|test)\.tsx?")
IMAGE = re.compile(r"sha256:[a-f0-9]{64}")


def validate_web_ownership(
    owned_build: list[str], owned_test: list[str], tracked: set[str]
) -> None:
    """Model-authored tests are additions; old independent acceptance stays intact."""
    for paths, pattern in ((owned_build, BUILD), (owned_test, TEST)):
        if not isinstance(paths, list) or not paths or len(paths) != len(set(paths)):
            raise ValueError("web lanes require unique, nonempty owned paths")
        for name in paths:
            if not isinstance(name, str) or not pattern.fullmatch(name):
                raise ValueError("web ownership outside the source/test boundary")
    if set(owned_test) & tracked:
        raise ValueError("web test lane can add new tests only")


def _snapshot(tree: Path, stage: Path) -> None:
    root = tree.resolve(strict=True)
    total = count = 0
    for folder in ("src", "tests"):
        directory = root / "apps" / "desk" / folder
        if directory.resolve(strict=True) != directory or not directory.is_dir():
            raise ValueError(
                "desk source/test directories must be real directories in the candidate"
            )
        for path in directory.rglob("*"):
            if path.is_symlink():
                raise ValueError("web snapshots do not follow symlinks")
            if path.is_dir():
                continue
            name = path.relative_to(root).as_posix()
            if not (BUILD.fullmatch(name) or TEST.fullmatch(name)):
                raise ValueError(f"unsupported web snapshot file {name}")
            mode = path.stat()
            count += 1
            total += mode.st_size
            if (
                not stat.S_ISREG(mode.st_mode)
                or mode.st_size > 2_000_000
                or count > 2048
                or total > 16_000_000
            ):
                raise ValueError(
                    "web snapshot contains a special file or exceeds the input budget"
                )
            dest = stage / folder / path.relative_to(directory)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(path.read_bytes())
            dest.chmod(0o444)
    if not (stage / "src" / "main.tsx").is_file():
        raise ValueError("desk bootstrap requires apps/desk/src/main.tsx")
    stage.chmod(0o755)
    for item in stage.rglob("*"):
        if item.is_dir():
            item.chmod(0o755)


def _local_docker() -> list[str]:
    if not shutil.which("docker"):
        raise RuntimeError("web verification requires a local Docker installation")
    configured = os.environ.get("DOCKER_HOST")
    if configured and not configured.startswith("unix:///"):
        raise ValueError("web verification requires a local Unix Docker socket")
    sockets = (
        [Path(configured[7:])]
        if configured
        else [
            Path("/var/run/docker.sock"),
            Path.home() / ".docker/run/docker.sock",
            Path("/run/user") / str(os.getuid()) / "docker.sock",
        ]
    )
    for sock in sockets:
        if sock.is_socket():
            return ["docker", "--host", "unix://" + str(sock)]
    raise RuntimeError("start the local Docker daemon before web verification")


def verify_web(
    tree: Path,
    *,
    image: str,
    timeout: int,
    complete: bool,
    integration_checks: list[dict] | None = None,
) -> list[dict]:
    if not isinstance(image, str) or not IMAGE.fullmatch(image):
        raise ValueError(
            "web image must be a full local image ID sha256:<64 hex digits>"
        )
    if (
        type(timeout) is not int
        or not 1 <= timeout <= 1800
        or type(complete) is not bool
    ):
        raise ValueError("invalid web verification timeout or scope")
    docker = _local_docker()
    gates = ["typecheck", "unit"]
    reports = []
    if integration_checks is not None:
        if (
            not complete
            or len(integration_checks) != len(gates)
            or any(
                not isinstance(check, dict)
                or check.get("argv") != ["desk-image-gate", gate]
                or check.get("backend") != "docker"
                or check.get("image") != image
                or type(check.get("exit_code")) is not int
                or check["exit_code"] != 0
                for gate, check in zip(gates, integration_checks)
            )
        ):
            raise ValueError("invalid integration receipt for web release")
        reports = [
            {**check, "reused_from": "integration"} for check in integration_checks
        ]
        gates = []
    if complete:
        gates.extend(["build", "browser"])
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryDirectory(prefix="aq-web-gates-") as folder:
        stage = Path(folder)
        if any(x in str(stage) for x in (",", "\n", "\r")):
            raise ValueError("unsupported temporary directory for Docker mount")
        _snapshot(tree, stage)
        for gate in gates:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("web verification deadline exhausted")
            name = "aegis-web-" + uuid.uuid4().hex
            command = docker + [
                "run",
                "--rm",
                "--pull=never",
                "--name",
                name,
                "--init",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--pids-limit=192",
                "--cpus=2",
                "--memory=2g",
                "--shm-size=256m",
                "--user=65534:65534",
                "--tmpfs=/tmp:rw,nosuid,nodev,size=512m,mode=1777",
                "--env=HOME=/tmp",
                "--env=CI=1",
                "--workdir=/tmp",
                "--mount",
                f"type=bind,source={stage},target=/candidate,readonly",
                "--entrypoint=/opt/desk/node",
                image,
                "/opt/desk/run.mjs",
                gate,
            ]

            def cleanup(container=name):
                try:
                    subprocess.run(
                        docker + ["rm", "-f", container],
                        capture_output=True,
                        timeout=10,
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass

            result = _limited_run(command, remaining, cleanup=cleanup)
            reports.append(
                {
                    "argv": ["desk-image-gate", gate],
                    "backend": "docker",
                    "image": image,
                    **result,
                }
            )
    return reports
