from __future__ import annotations

from pathlib import Path

from aegis.observability.manifests import local_build_fingerprint


def test_build_fingerprint_excludes_python_cache_artifacts(tmp_path: Path) -> None:
    (tmp_path / "aegis/__pycache__").mkdir(parents=True)
    (tmp_path / "aegis/source.py").write_text("VALUE = 1\n")
    (tmp_path / "aegis/__pycache__/source.pyc").write_bytes(b"first")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'\n")
    (tmp_path / "uv.lock").write_text("version = 1\n")
    first = local_build_fingerprint(tmp_path)
    (tmp_path / "aegis/__pycache__/source.pyc").write_bytes(b"second")
    second = local_build_fingerprint(tmp_path)
    assert first == second


def test_build_fingerprint_tracks_terminal_sources_without_local_builds(tmp_path: Path) -> None:
    terminal = tmp_path / "apps/terminal"
    terminal.mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'\n")
    (tmp_path / "uv.lock").write_text("version = 1\n")
    lock = terminal / "package-lock.json"
    lock.write_text('{"version": 1}')
    initial = local_build_fingerprint(tmp_path)

    for name in ("node_modules", "dist", "test-results", "playwright-report"):
        (terminal / name).mkdir()
        (terminal / name / "artifact.js").write_text(f"generated {name}")
    assert local_build_fingerprint(tmp_path) == initial

    lock.write_text('{"version": 2}')
    assert local_build_fingerprint(tmp_path) != initial
