"""Execute a fixed test command against a read-only candidate tree."""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from factory_engine import WaitingForWorker


def network_filter(handle):
    """Export a libseccomp network-deny policy to a descriptor consumed by bubblewrap."""
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    lib.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
    policy = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not policy:
        raise RuntimeError("libseccomp could not initialize")
    try:
        for name in (
            "socket",
            "socketcall",
            "connect",
            "bind",
            "listen",
            "accept",
            "accept4",
            "io_uring_setup",
            "ptrace",
            "mount",
            "unshare",
            "setns",
        ):
            syscall = lib.seccomp_syscall_resolve_name(name.encode())
            if syscall >= 0 and lib.seccomp_rule_add(
                policy, 0x00050000 | errno.EPERM, syscall, 0
            ):
                raise RuntimeError(f"cannot deny {name}")
        if lib.seccomp_export_bpf(policy, handle.fileno()):
            raise RuntimeError("could not export network policy")
        handle.seek(0)
    finally:
        lib.seccomp_release(policy)


def _limited_run(argv, timeout, pass_fds=(), cleanup=None):
    # stdout is drained to disk, even when the retained diagnostic is truncated.
    stop_path = os.environ.get("AQ_FACTORY_STOP_FILE")
    marker = Path(stop_path) if stop_path else None
    if marker is not None and marker.exists():
        raise WaitingForWorker(
            "verification paused by campaign; resume to repeat this attempt"
        )
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            pass_fds=pass_fds,
        )
        while True:
            remaining = deadline - time.monotonic()
            canceled = marker is not None and marker.exists()
            if remaining <= 0 or canceled:
                try:
                    if cleanup:
                        cleanup()
                finally:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                if canceled:
                    raise WaitingForWorker(
                        "verification paused by campaign; resume to repeat this attempt"
                    )
                raise TimeoutError(f"verification exceeded {timeout}s")
            try:
                rc = proc.wait(timeout=min(remaining, 0.2) if marker else remaining)
                break
            except subprocess.TimeoutExpired:
                continue
        size = output.tell()
        output.seek(max(0, size - 15000))
        tail = output.read().decode(errors="replace")[-14000:]
        if rc:
            raise RuntimeError(f"verification exit {rc}\n{tail}")
        return {"exit_code": rc, "output_tail": tail, "output_bytes": size}


def verify(
    tree: Path,
    commands: list[list[str]],
    *,
    backend: str,
    python: Path,
    image: str | None,
    timeout: int,
) -> list[dict]:
    """The caller, never the model, chooses the verification argv sequences."""
    if not 1 <= timeout <= 1800:
        raise ValueError("test timeout must be 1..1800 seconds")
    runs = []
    for args in commands:
        if backend == "docker":
            if not image or not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
                raise ValueError("Docker requires a prebuilt local sha256 image ID")
            import uuid

            name = f"aq-check-{uuid.uuid4().hex[:16]}"
            cmd = [
                "docker",
                "run",
                "--rm",
                "--name",
                name,
                "--pull=never",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--pids-limit=128",
                "--memory=4g",
                "--cpus=2",
                "--user=65534:65534",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,size=512m",
                "--env",
                "HOME=/tmp",
                "--env",
                "PYTHONDONTWRITEBYTECODE=1",
                "--env",
                "PYTHONPATH=/work",
                "--env",
                "OPENBLAS_NUM_THREADS=1",
                "--env",
                "OMP_NUM_THREADS=1",
                "--volume",
                f"{tree.resolve()}:/work:ro",
                "--workdir=/work",
                "--entrypoint=python",
                image,
                *args,
            ]

            def clean(container_name=name):
                subprocess.run(
                    ["docker", "rm", "-f", container_name],
                    capture_output=True,
                    timeout=12,
                    check=False,
                )

            result = _limited_run(cmd, timeout, cleanup=clean)
        elif backend == "bwrap":
            if (
                platform.system() != "Linux"
                or not shutil.which("bwrap")
                or not shutil.which("prlimit")
            ):
                raise RuntimeError(
                    "Linux verification requires bubblewrap and prlimit; use Docker on macOS"
                )
            # Normalize ".." while retaining the virtualenv's interpreter symlink.
            exe = Path(os.path.abspath(python))
            if not exe.is_file():
                raise ValueError(
                    "supply the trusted Python interpreter with the project's dependencies"
                )
            import json

            paths = json.loads(
                subprocess.check_output(
                    [
                        str(exe),
                        "-I",
                        "-c",
                        "import json,sys; print(json.dumps([sys.prefix,sys.base_prefix]))",
                    ],
                    text=True,
                    timeout=8,
                )
            )
            with tempfile.TemporaryFile() as filt:
                network_filter(filt)
                cmd = [
                    "prlimit",
                    "--as=6442450944",
                    "--fsize=67108864",
                    "--nofile=512",
                    "--cpu=" + str(timeout + 3),
                    "--",
                    "bwrap",
                    "--die-with-parent",
                    "--new-session",
                    "--unshare-user",
                    "--unshare-pid",
                    "--unshare-ipc",
                    "--unshare-uts",
                    "--cap-drop",
                    "ALL",
                    "--clearenv",
                    "--proc",
                    "/proc",
                    "--dev",
                    "/dev",
                    "--tmpfs",
                    "/tmp",
                ]
                for root in dict.fromkeys(["/usr", "/lib", "/lib64", *paths]):
                    if Path(root).is_dir():
                        cmd += ["--ro-bind", root, root]
                cmd += [
                    "--ro-bind",
                    str(tree.resolve()),
                    "/work",
                    "--chdir",
                    "/work",
                    "--setenv",
                    "PATH",
                    f"{exe.parent}:/usr/bin",
                    "--setenv",
                    "HOME",
                    "/tmp",
                    "--setenv",
                    "PYTHONPATH",
                    "/work",
                    "--setenv",
                    "PYTHONDONTWRITEBYTECODE",
                    "1",
                    "--setenv",
                    "OPENBLAS_NUM_THREADS",
                    "1",
                    "--setenv",
                    "OMP_NUM_THREADS",
                    "1",
                    "--seccomp",
                    str(filt.fileno()),
                    "--",
                    str(exe),
                    *args,
                ]
                result = _limited_run(cmd, timeout, pass_fds=(filt.fileno(),))
        else:
            raise ValueError("select bwrap or docker")
        runs.append({"argv": ["python", *args], "backend": backend, **result})
    return runs
