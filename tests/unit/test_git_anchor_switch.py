"""Root-owned git 2.98 anchor wiring for runtime, witness and host issuers."""

from __future__ import annotations

from pathlib import Path

from llm_loop.runtime import git_anchor
from llm_loop.runtime import service_control as sc
from llm_loop.tools import escalation

ANCHOR_DIR = "/usr/local/lfl-git-2.98/bin"
ROOT = Path(__file__).resolve().parents[2]


def test_with_git_anchor_prepends_once(monkeypatch) -> None:
    monkeypatch.setattr(git_anchor, "git_anchor_bin_dir", lambda: ANCHOR_DIR)
    assert git_anchor.with_git_anchor("/usr/bin:/bin") == f"{ANCHOR_DIR}:/usr/bin:/bin"
    assert (
        git_anchor.with_git_anchor(f"{ANCHOR_DIR}:/usr/bin:/bin")
        == f"{ANCHOR_DIR}:/usr/bin:/bin"
    )
    assert git_anchor.with_git_anchor("") == ANCHOR_DIR


def test_with_git_anchor_absent_keeps_path(monkeypatch) -> None:
    monkeypatch.setattr(git_anchor, "git_anchor_bin_dir", lambda: None)
    assert git_anchor.with_git_anchor("/usr/bin:/bin") == "/usr/bin:/bin"


def test_git_anchor_rejects_non_root_or_writable_wrapper(
    tmp_path, monkeypatch
) -> None:
    wrapper = tmp_path / "bin" / "git"
    wrapper.parent.mkdir()
    wrapper.write_text("#!/bin/sh\n")
    wrapper.chmod(0o775)
    monkeypatch.setattr(git_anchor, "_GIT_ANCHOR_EXE", wrapper)
    # A path under a non-root temp dir is not the trusted anchor even when the
    # bits look executable.
    assert git_anchor.git_anchor_bin_dir() is None


def test_service_control_env_prepends_git_anchor(monkeypatch) -> None:
    monkeypatch.setattr(git_anchor, "git_anchor_bin_dir", lambda: ANCHOR_DIR)
    env = sc._control_subprocess_env(code_root="/tmp/lfl-code", runtime_root="/tmp/lfl-rt")
    assert env["PATH"].startswith(f"{ANCHOR_DIR}:")


def test_witness_git_env_prepends_anchor_without_mutating_base(monkeypatch) -> None:
    monkeypatch.setattr(git_anchor, "git_anchor_bin_dir", lambda: ANCHOR_DIR)
    env = escalation._witness_git_env()
    assert env["PATH"] == f"{ANCHOR_DIR}:/usr/bin:/bin"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_NO_REPLACE_OBJECTS"] == "1"
    assert escalation._WITNESS_GIT_ENV["PATH"] == "/usr/bin:/bin"


def test_restart_mirror_prepends_service_path_git_anchor() -> None:
    script = (ROOT / "scripts" / "restart_mirror.sh").read_text(encoding="utf-8")
    block = script.split("_prep_dsh_env() {", 1)[1].split("\n}\n", 1)[0]
    assert f'lfl_git_bin_dir="{ANCHOR_DIR}"' in block
    assert 'export PATH="$lfl_git_bin_dir:$PATH"' in block
    assert block.index('export PATH="$lfl_git_bin_dir:$PATH"') < block.index(
        'export DSH_HOME='
    )


def test_launch_applies_git_anchor_before_service_entry() -> None:
    launch = (ROOT / "src" / "llm_loop" / "runtime" / "launch.py").read_text(
        encoding="utf-8"
    )
    assert 'os.environ["PATH"] = with_git_anchor(os.environ.get("PATH"))' in launch
    assert launch.index('os.environ["PATH"] = with_git_anchor') < launch.index(
        "runpy.run_module(_SERVICES[args.service]"
    )


def test_host_issuers_pin_root_owned_git_anchor() -> None:
    for rel in (
        "scripts/host_task_lease_issuer.py",
        "scripts/dev_commit_host_authority.py",
        "scripts/premerge_host_snapshot_issuer.py",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert f'"{ANCHOR_DIR}/git"' in text, rel
        # 无 anchor 宿主（如 Linux CI）：仅 _git_bin() 的 2 处 return 可回退 /usr/bin/git；
        # 参数位置不得裸用（必须经 _git_bin()）。
        assert "def _git_bin()" in text, rel
        assert text.count('"/usr/bin/git"') == 2, rel
        assert '["/usr/bin/git"' not in text, rel


def test_with_git_anchor_shell_restores_anchor_after_login_profile(monkeypatch) -> None:
    monkeypatch.setattr(git_anchor, "git_anchor_bin_dir", lambda: ANCHOR_DIR)
    assert git_anchor.with_git_anchor_shell("echo hi") == (
        f'export PATH="{ANCHOR_DIR}:$PATH"; echo hi'
    )


def test_with_git_anchor_shell_absent_keeps_command(monkeypatch) -> None:
    monkeypatch.setattr(git_anchor, "git_anchor_bin_dir", lambda: None)
    assert git_anchor.with_git_anchor_shell("echo hi") == "echo hi"


def test_sandbox_exec_argv_anchors_login_shell_command(monkeypatch) -> None:
    from llm_loop.tools import sandbox as sbx

    monkeypatch.setattr(git_anchor, "git_anchor_bin_dir", lambda: ANCHOR_DIR)
    argv = sbx.sandbox_exec_argv("git --version", "/w")
    assert argv[-3:] == [
        "/bin/bash",
        "-lc",
        f'export PATH="{ANCHOR_DIR}:$PATH"; git --version',
    ]


def test_execute_command_argv_mode_accepts_anchored_shell_tail(monkeypatch) -> None:
    from llm_loop.tools import sandbox as sbx
    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    monkeypatch.setattr(git_anchor, "git_anchor_bin_dir", lambda: ANCHOR_DIR)
    wrapped = sbx.sandbox_exec_argv("echo hi", "/w")
    out, ok = ExecuteCommandTool._sandbox_exec_argv(
        wrapped, "echo hi", ["/bin/echo", "hi"]
    )
    assert ok is True
    assert out[:3] == wrapped[:3]
    assert out[-2:] == ["/bin/echo", "hi"]


def test_task_sandbox_login_shell_uses_anchor_helper() -> None:
    text = (ROOT / "src" / "llm_loop" / "tools" / "task_sandbox.py").read_text(
        encoding="utf-8"
    )
    assert "with_git_anchor_shell(command)" in text


def test_sandbox_exec_login_command_resolves_anchor_git(tmp_path) -> None:
    import subprocess
    import sys

    import pytest

    from llm_loop.tools import sandbox as sbx

    if sys.platform != "darwin" or git_anchor.git_anchor_bin_dir() is None:
        pytest.skip("no macOS root-owned git anchor on this host")
    if not sbx.sandbox_exec_available():
        pytest.skip("sandbox-exec unavailable on this host")
    proc = subprocess.run(
        sbx.sandbox_exec_argv("which git", str(tmp_path)),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == f"{ANCHOR_DIR}/git"
