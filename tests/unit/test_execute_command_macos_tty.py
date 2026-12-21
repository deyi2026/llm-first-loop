"""Terminal diagnostics must not launch Terminal or replay an arbitrary script."""
from __future__ import annotations

import shlex
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus
from llm_loop.tools.builtin import macos_tty
from llm_loop.tools.builtin.execute_command import ExecuteCommandTool
from llm_loop.tools.registry import ToolRegistry
from tests import env_channel


def _nested_denial(result: ToolResult, *, auto: bool = False) -> bool:
    """A sandboxed Web job cannot install another Seatbelt profile."""
    if not env_channel.nested_sandbox_exec():
        return False
    if auto:
        assert result.status == ToolResultStatus.FAILURE, result.content
        assert result.error_type == "tty_probe_unavailable"
    else:
        assert result.status == ToolResultStatus.ERROR, result.content
        assert "sandbox_apply" in result.content and "Operation not permitted" in result.content
    assert "dev_tty_open=OK" not in result.content
    return True


def test_tty_probe_requires_macos_sandbox(tmp_path: Path):
    result = ExecuteCommandTool(sandbox_mode="none").execute(tty_probe=True, workdir=str(tmp_path))
    assert result.error_type == "tty_probe_unavailable"


@pytest.mark.parametrize("extra", [
    {"command": "echo hello"}, {"argv": ["sudo", "true"]}, {"run_in_background": True},
    {"host_grant_id": "grant"}, {"escalation_token": "unused"}, {"tty_probe": "yes"},
])
def test_probe_cannot_carry_commands_or_authority(extra, tmp_path: Path):
    result = ExecuteCommandTool(sandbox_mode="sandbox-exec").execute(
        workdir=str(tmp_path), **{"tty_probe": True, **extra},
    )
    assert result.error_type == "tty_probe_invalid"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt and BSD script")
def test_real_tty_probe_and_ordinary_command(tmp_path: Path):
    audit = tmp_path / "audit"
    audit.mkdir()
    tool = ExecuteCommandTool(sandbox_mode="sandbox-exec", safety_audit_dir=audit)
    result = tool.execute(tty_probe=True, workdir=str(tmp_path))
    if _nested_denial(result):
        return
    assert result.status == ToolResultStatus.SUCCESS, result.content
    assert "dev_tty_open=OK" in result.content and "stdin_tty=yes" in result.content
    assert "sandbox-exec" in result.content
    normal = tool.execute(argv=["/bin/sh", "-c", "test ! -t 1 && echo normal"], workdir=str(tmp_path))
    assert normal.status == ToolResultStatus.SUCCESS and "normal" in normal.content
    denial = tool.execute(command="touch audit/denied", workdir=str(tmp_path))
    assert denial.status != ToolResultStatus.SUCCESS and not (audit / "denied").exists()


@pytest.mark.parametrize("cmd", [
    "open -a Terminal deploy.command",
    "sudo open -a Terminal tty_probe.command",
    "echo open -a Terminal tty_probe.command",
    "open -a TextEdit tty_probe.command",
    "open -a Terminal $(echo tty_probe.command)",
    "open -a Terminal '$HOME/tty_probe.command'",
    "open -a Terminal tty_probe.command.bak",
    "open -a Terminal 'unmatched/tty_probe.command",
])
def test_unrelated_actions_are_unchanged(cmd):
    args = {"command": cmd}
    assert ExecuteCommandTool(sandbox_mode="sandbox-exec").prepare_tty_probe(args) is args


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
@pytest.mark.parametrize("request_args", [
    {"tty_probe": True},
    {"command": 'open -a Terminal ".tmp/tty_probe.command"'},
    {"argv": ["/usr/bin/open", "-a", "Terminal.app", "folder with spaces/pty-probe.command"]},
])
def test_registry_sees_probe_and_never_runs_document(request_args, tmp_path: Path):
    folder = tmp_path / ".tmp"
    folder.mkdir()
    script = folder / "tty_probe.command"
    script.write_text("#!/bin/sh\ntouch unexpected\n")
    script.chmod(0o700)
    registry = ToolRegistry()
    registry.register(ExecuteCommandTool(sandbox_mode="sandbox-exec"))
    call = ToolCall(id="probe", name="execute_command", arguments={**request_args, "workdir": str(tmp_path)})
    result = registry.execute(call)
    assert not (tmp_path / "unexpected").exists()
    assert call.arguments == {**request_args, "workdir": str(tmp_path)}
    if _nested_denial(result):
        return
    assert result.status == ToolResultStatus.SUCCESS, result.content
    assert "[tty_probe]" in result.content and "dev_tty_open=OK" in result.content
    assert "未启动 Terminal" in result.content


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_registry_blocks_before_execution(tmp_path: Path):
    registry = ToolRegistry(exec_mode="blocked")
    registry.register(ExecuteCommandTool(sandbox_mode="sandbox-exec"))
    result = registry.execute(ToolCall(id="blocked", name="execute_command", arguments={
        "tty_probe": True, "workdir": str(tmp_path),
    }))
    assert result.status == ToolResultStatus.BLOCKED and "EXEC_MODE" in result.content


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_mixed_script_has_no_partial_side_effects(tmp_path: Path):
    tool = ExecuteCommandTool(sandbox_mode="sandbox-exec")
    args = {"command": 'cd . && open -a Terminal .tmp/tty_probe.command; echo "open_rc=$?"; touch after'}
    result = tool.prepare_tty_probe(args)
    assert isinstance(result, ToolResult) and result.error_type == "tty_probe_compound"
    registry = ToolRegistry()
    registry.register(tool)
    reply = registry.execute(ToolCall(id="mixed", name="execute_command", arguments={
        **args, "workdir": str(tmp_path),
    }))
    assert reply.tool_call_id == "mixed" and reply.error_type == "tty_probe_compound"
    assert not (tmp_path / "after").exists()


def test_review_sees_only_the_actual_probe_argv(monkeypatch, tmp_path: Path):
    seen = []

    class Review:
        def check_shell(self, sid, cmd, target):
            seen.append((cmd, target))
            return SimpleNamespace(allowed=False, reason="test denial")

    monkeypatch.setattr(macos_tty, "available", lambda mode: True)
    registry = ToolRegistry()
    registry.register(ExecuteCommandTool(sandbox_mode="auto"))
    registry.set_review_admission(Review())
    result = registry.execute(ToolCall(id="review", name="execute_command", arguments={
        "command": "open -a Terminal .tmp/tty_probe.command", "workdir": str(tmp_path),
    }))
    assert result.error_type == "E2_REVIEW_ADMISSION"
    assert seen == [(shlex.join(macos_tty.PROBE_ARGV), str(tmp_path))]


def test_no_unsandboxed_fallback_when_auto_backend_changes(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(macos_tty, "available", lambda mode: True)
    tool = ExecuteCommandTool(sandbox_mode="auto")
    monkeypatch.setattr(tool, "_apply_sandbox_policy", lambda *a: (None, "unavailable"))
    result = tool.execute(tty_probe=True, workdir=str(tmp_path))
    assert result.error_type == "tty_probe_unavailable"


def test_legacy_probe_does_not_consume_approval(monkeypatch):
    monkeypatch.setattr(macos_tty, "available", lambda mode: True)
    tool = ExecuteCommandTool(sandbox_mode="auto")
    result = tool.execute(command="open -a Terminal tty_probe.command", escalation_id="never-consume")
    assert result.error_type == "tty_probe_invalid"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_pty_child_failure_does_not_rerun(monkeypatch, tmp_path: Path):
    tool = ExecuteCommandTool(sandbox_mode="sandbox-exec")
    failing = (*macos_tty.PROBE_ARGV[:-1], "open('count','a').write('x'); raise SystemExit(23)")
    monkeypatch.setattr(macos_tty, "PROBE_ARGV", failing)
    result = tool.execute(tty_probe=True, workdir=str(tmp_path))
    if _nested_denial(result):
        assert not (tmp_path / "count").exists()
        return
    assert result.status == ToolResultStatus.FAILURE and "退出码 23" in result.content
    assert (tmp_path / "count").read_text() == "x"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_real_legacy_readback_uses_live_data_not_a_stale_file(tmp_path: Path):
    folder = tmp_path / ".tmp"
    folder.mkdir()
    old = folder / "tty_probe_result.txt"
    old.write_text("STALE_TEST_RESULT")
    registry = ToolRegistry()
    registry.register(ExecuteCommandTool(sandbox_mode="auto"))
    result = registry.execute(ToolCall(id="legacy", name="execute_command", arguments={
        "command": f'cd "{tmp_path}" && open -a Terminal .tmp/tty_probe.command; echo "open_rc=$?"; '
                   'sleep 2; ls -la .tmp/tty_probe_result.txt 2>&1; cat .tmp/tty_probe_result.txt 2>&1',
        "workdir": str(tmp_path),
    }))
    assert "STALE_TEST_RESULT" not in result.content
    assert old.read_text() == "STALE_TEST_RESULT"
    if _nested_denial(result, auto=True):
        return
    assert result.status == ToolResultStatus.SUCCESS, result.content
    assert "dev_tty_open=OK" in result.content


def test_legacy_creation_chain_is_not_partially_run():
    command = ("cd . && printf test > .tmp/tty_probe.command && chmod +x .tmp/tty_probe.command "
               "&& open -a Terminal .tmp/tty_probe.command 2>&1; sleep 3; cat .tmp/tty_probe_result.txt 2>&1")
    assert macos_tty.launch_kind(command, None) == "compound"
