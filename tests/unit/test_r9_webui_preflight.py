"""Exercise the real Node filesystem probe, not a mocked R9 verdict."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is required by the WebUI gate")


@pytest.fixture
def probe(tmp_path: Path) -> Path:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    return Path(shutil.copyfile(ROOT / "scripts/r9_webui_preflight.mjs", scripts / "r9_webui_preflight.mjs"))


def _run(probe: Path) -> subprocess.CompletedProcess[str]:
    assert NODE is not None
    return subprocess.run([NODE, str(probe)], capture_output=True, text=True, timeout=10)


def test_creates_exact_nested_cache_and_cleans_only_probe_files(probe: Path) -> None:
    result = _run(probe)
    assert result.returncode == 0, result.stderr
    assert "R9_WEBUI_PREFLIGHT_OK" in result.stdout
    home = probe.parent.parent / "data/.ci-test-home"
    assert (home / "tmp").is_dir()
    assert (home / "vite-cache/vitest").is_dir()
    assert not list(home.rglob(".r9-probe-*"))


def test_preserves_existing_vitest_results(probe: Path) -> None:
    cache = probe.parent.parent / "data/.ci-test-home/vite-cache/vitest"
    cache.mkdir(parents=True)
    result_file = cache / "results.json"
    result_file.write_bytes(b'{"existing":true}')
    before = result_file.stat().st_mtime_ns
    result = _run(probe)
    assert result.returncode == 0, result.stderr
    assert result_file.read_bytes() == b'{"existing":true}'
    assert result_file.stat().st_mtime_ns == before


def test_refuses_symlinked_cache_without_touching_target(probe: Path) -> None:
    home = probe.parent.parent / "data/.ci-test-home"
    home.mkdir(parents=True)
    target = probe.parent.parent / "other-cache"
    target.mkdir()
    (home / "vite-cache").symlink_to(target, target_is_directory=True)
    result = _run(probe)
    assert result.returncode == 78
    assert "R9_WEBUI_ENV_UNAVAILABLE" in result.stderr
    assert "UNSAFE_PATH" in result.stderr
    assert not list(target.iterdir())


def test_reports_nested_vitest_mkdir_denial_before_review(probe: Path) -> None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root bypasses ordinary directory mode restrictions")
    cache = probe.parent.parent / "data/.ci-test-home/vite-cache"
    cache.mkdir(parents=True)
    cache.chmod(0o500)
    try:
        result = _run(probe)
        assert result.returncode == 78
        assert "R9_WEBUI_ENV_UNAVAILABLE" in result.stderr
        assert "vite-cache/vitest" in result.stderr
        assert "EACCES" in result.stderr or "EPERM" in result.stderr
        assert not (cache / "vitest").exists()
    finally:
        cache.chmod(0o700)


def test_refuses_symlinked_existing_results(probe: Path) -> None:
    cache = probe.parent.parent / "data/.ci-test-home/vite-cache/vitest"
    cache.mkdir(parents=True)
    target = probe.parent.parent / "other-results.json"
    target.write_bytes(b"untouched")
    (cache / "results.json").symlink_to(target)
    result = _run(probe)
    assert result.returncode == 78
    assert "UNSAFE_PATH" in result.stderr
    assert target.read_bytes() == b"untouched"


def test_reports_read_only_existing_results_without_truncation(probe: Path) -> None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root bypasses ordinary file mode restrictions")
    cache = probe.parent.parent / "data/.ci-test-home/vite-cache/vitest"
    cache.mkdir(parents=True)
    result_file = cache / "results.json"
    result_file.write_bytes(b"keep")
    result_file.chmod(0o400)
    try:
        result = _run(probe)
        assert result.returncode == 78
        assert "vite-cache/vitest/results.json" in result.stderr
        assert result_file.read_bytes() == b"keep"
    finally:
        result_file.chmod(0o600)

def test_refuses_discovery_symlink_before_creating_cache(probe: Path) -> None:
    root = probe.parent.parent
    webui = root / "webui"
    webui.mkdir()
    outside = root / "outside"
    outside.mkdir()
    marker = outside / "marker"
    marker.write_text("keep")
    (webui / ".tmp-tmp").symlink_to(outside, target_is_directory=True)
    result = _run(probe)
    assert result.returncode == 78
    assert "UNSAFE_PATH webui/.tmp-tmp" in result.stderr
    # Global test isolation creates data/ before this fixture runs.
    assert not (root / "data/.ci-test-home").exists()
    assert marker.read_text() == "keep"


def test_refuses_nested_source_symlink(probe: Path) -> None:
    root = probe.parent.parent
    source = root / "webui/src"
    source.mkdir(parents=True)
    (source / "broken").symlink_to(root / "missing", target_is_directory=True)
    result = _run(probe)
    assert result.returncode == 78
    assert "UNSAFE_PATH webui/src/broken" in result.stderr


def test_allows_shared_dependencies_and_generated_dist(probe: Path) -> None:
    root = probe.parent.parent
    webui = root / "webui"
    webui.mkdir()
    for name in ("node_modules", "dist"):
        (webui / name).symlink_to(root / "missing", target_is_directory=True)
    result = _run(probe)
    assert result.returncode == 0, result.stderr
