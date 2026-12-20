"""Pyright 测量有效性护栏的正反例（TASK-6949dc14-002 / TASK-10c9004a-004）.

锁定三件事：
1. bench_pyright_wallclock.py 的 cleanup 不再因沙箱内 killpg EPERM 崩溃而丢失测量事实；
2. check_static_diagnostics.py 的 pyright 墙钟预算可通过 CLI/env 参数化；
3. 连续 UNKNOWN 达阈值时按配置 WARN/FAIL——应拦输入（第 N 次连续 UNKNOWN）
   实测被拦（exit 4），真实诊断数据取得后计数清零。
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from scripts import bench_pyright_wallclock as bench
from scripts import check_static_diagnostics as gate


def test_bench_wait_group_gone_permission_error_is_treated_as_gone(monkeypatch) -> None:
    def deny(pgid: int, sig: int) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(bench.os, "killpg", deny)
    assert bench._wait_group_gone(12345, timeout_s=0.05) is True


def test_bench_reap_permission_error_returns_fact_without_raising(monkeypatch) -> None:
    def deny(pgid: int, sig: int) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(bench.os, "killpg", deny)
    assert bench._reap(12345) == "permission_denied"


def test_bench_reap_process_already_gone(monkeypatch) -> None:
    def gone(pgid: int, sig: int) -> None:
        raise ProcessLookupError(3, "No such process")

    monkeypatch.setattr(bench.os, "killpg", gone)
    assert bench._reap(12345) == "group_gone"


def _fake_wallclock(
    monkeypatch: pytest.MonkeyPatch, version_line: str, captured: dict | None = None
) -> None:
    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):
        if len(cmd) > 1 and cmd[1] == "-m" and "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=version_line, stderr="")
        return real_run(cmd, *args, **kwargs)

    def fake_group(argv, *, cwd, env, timeout_s):
        if captured is not None:
            captured["timeout_s"] = timeout_s
        raise subprocess.TimeoutExpired(argv, timeout_s)

    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    monkeypatch.setattr(gate, "_run_analyzer_in_own_group", fake_group)


def test_pyright_budget_parameterized_via_cli(tmp_path, monkeypatch, capsys) -> None:
    captured: dict = {}
    _fake_wallclock(monkeypatch, "pyright 1.1.411\n", captured)
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_STREAK_FILE", str(tmp_path / "streak.json"))
    monkeypatch.setattr(
        sys,
        "argv",
        ["check_static_diagnostics.py", "--tool", "pyright", "--pyright-budget-s", "17"],
    )
    assert gate.main() == 0
    out = capsys.readouterr().out
    assert captured["timeout_s"] == 17
    assert "exceeded_17s" in out


def test_pyright_budget_parameterized_via_env(tmp_path, monkeypatch, capsys) -> None:
    captured: dict = {}
    _fake_wallclock(monkeypatch, "pyright 1.1.411\n", captured)
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_STREAK_FILE", str(tmp_path / "streak.json"))
    monkeypatch.setenv("LFL_STATIC_DIAG_PYRIGHT_BUDGET_S", "23")
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "pyright"])
    assert gate.main() == 0
    assert captured["timeout_s"] == 23
    assert "exceeded_23s" in capsys.readouterr().out


def test_invalid_unknown_mode_fails_closed(tmp_path, monkeypatch) -> None:
    _fake_wallclock(monkeypatch, "pyright 1.1.411\n")
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_STREAK_FILE", str(tmp_path / "streak.json"))
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_MODE", "bogus")
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "pyright"])
    with pytest.raises(ValueError):
        gate.main()


def test_consecutive_unknown_fail_mode_blocks_threshold_input(
    tmp_path, monkeypatch, capsys
) -> None:
    """RULE-AI-35 应拦输入实测：连续第 2 次 UNKNOWN（threshold=2, mode=fail）必须被拦。"""
    _fake_wallclock(monkeypatch, "pyright 1.1.411\n")
    streak = tmp_path / "streak.json"
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_STREAK_FILE", str(streak))
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_THRESHOLD", "2")
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_MODE", "fail")
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "pyright"])

    assert gate.main() == 0
    out1 = capsys.readouterr()
    assert "consecutive_unknown=1" in out1.out
    assert "UNKNOWN_ESCALATION" not in out1.err

    assert gate.main() == 4
    out2 = capsys.readouterr()
    assert "consecutive_unknown=2" in out2.out
    assert "UNKNOWN_ESCALATION consecutive_unknown=2 >= threshold=2 mode=fail" in out2.err
    assert json.loads(streak.read_text())["pyright"]["consecutive_unknown"] == 2


def test_consecutive_unknown_warn_mode_never_blocks_but_reports(
    tmp_path, monkeypatch, capsys
) -> None:
    _fake_wallclock(monkeypatch, "pyright 1.1.411\n")
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_STREAK_FILE", str(tmp_path / "streak.json"))
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_THRESHOLD", "1")
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_MODE", "warn")
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "pyright"])
    assert gate.main() == 0
    err = capsys.readouterr().err
    assert "UNKNOWN_ESCALATION consecutive_unknown=1 >= threshold=1 mode=warn" in err


def test_complete_measurement_resets_consecutive_unknown_streak(
    tmp_path, monkeypatch, capsys
) -> None:
    streak = tmp_path / "streak.json"
    streak.write_text(json.dumps({"pyright": {"consecutive_unknown": 2}}), encoding="utf-8")
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_STREAK_FILE", str(streak))
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_THRESHOLD", "2")
    monkeypatch.setenv("LFL_STATIC_DIAG_UNKNOWN_MODE", "fail")
    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):
        if len(cmd) > 1 and cmd[1] == "-m" and "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="pyright 1.1.411\n", stderr="")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    monkeypatch.setattr(
        gate,
        "_run_analyzer_in_own_group",
        lambda argv, *, cwd, env, timeout_s: (0, json.dumps({"generalDiagnostics": []}), ""),
    )
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "pyright"])
    assert gate.main() == 0
    assert "status=complete" in capsys.readouterr().out
    assert "pyright" not in json.loads(streak.read_text())
