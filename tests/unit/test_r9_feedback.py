"""Local feedback never grants full-test qualification."""

import subprocess
import sys
from pathlib import Path

import pytest

from scripts import r9_feedback as feedback


def test_quick_includes_each_git_surface_once(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)

    git("init", "-q")
    (tmp_path / "old.py").write_text("x = 1\n")
    git("add", "old.py")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
    (tmp_path / "old.py").write_text("x = 2\n")
    (tmp_path / "stage.py").touch()
    git("add", "stage.py")
    (tmp_path / "new file.py").touch()
    (tmp_path / "notes.md").touch()
    assert feedback.command(tmp_path, "quick", [], "HEAD") == [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--",
        "new file.py",
        "old.py",
        "stage.py",
    ]


def test_empty_quick_has_no_success_path(monkeypatch, tmp_path):
    monkeypatch.setattr(feedback, "changed_python", lambda *_: [])
    with pytest.raises(ValueError, match="No changed"):
        feedback.command(tmp_path, "quick", [], "HEAD")


def test_focused_default_and_explicit_selection(tmp_path):
    node = "tests/test_example.py::test_one"
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_example.py").touch()
    default = feedback.command(tmp_path, "focused", [], "HEAD")
    assert default[-3:] == ["-m", "tier0 and not real_llm", "--"]
    explicit = feedback.command(tmp_path, "focused", [node, node], "HEAD")
    assert explicit[-4:] == ["-m", "not real_llm", "--", node]
    with pytest.raises((ValueError, OSError)):
        feedback.command(tmp_path, "focused", ["--collect-only"], "HEAD")


def test_focused_propagates_failure_and_isolates_home(monkeypatch):
    def run(cmd, *, cwd, env, check):
        assert cmd[1:3] == ["-m", "pytest"]
        assert Path(env["HOME"]).is_dir()
        assert env["PYTHONPATH"] == str(cwd / "src")
        return subprocess.CompletedProcess(cmd, 5)

    monkeypatch.setattr(feedback.subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", ["r9_feedback.py", "focused"])
    assert feedback.main() == 5
