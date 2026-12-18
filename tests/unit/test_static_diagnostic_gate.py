"""Adversarial tests for the immutable R9 diagnostic-debt ratchet."""

from __future__ import annotations

import collections
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import check_static_diagnostics as gate


def _diag(path: str = "src/example.py", code: str = "F401", line: str = "import os"):
    return (path, code, "Unused import", hashlib.sha256(line.encode()).hexdigest())


def test_exact_existing_debt_visible_but_not_new() -> None:
    key = _diag()
    new, resolved, touched = gate.evaluate(
        collections.Counter({key: 1}), collections.Counter({key: 1}), set()
    )
    assert not new and not resolved and not touched


def test_second_occurrence_of_known_error_is_blocked() -> None:
    key = _diag()
    new, resolved, _ = gate.evaluate(
        collections.Counter({key: 2}), collections.Counter({key: 1}), set()
    )
    assert new[key] == 1 and not resolved


def test_new_error_in_already_red_file_is_blocked() -> None:
    old = _diag()
    new_key = _diag(code="F821")
    new, _, _ = gate.evaluate(
        collections.Counter({old: 1, new_key: 1}),
        collections.Counter({old: 1}),
        set(),
    )
    assert new[new_key] == 1


def test_modified_file_must_be_zero_even_for_historical_issue() -> None:
    key = _diag()
    new, resolved, touched = gate.evaluate(
        collections.Counter({key: 1}),
        collections.Counter({key: 1}),
        {"src/example.py"},
    )
    assert not new and not resolved and touched == [key]


def test_resolved_old_diagnostic_never_counts_as_new() -> None:
    new, resolved, touched = gate.evaluate(
        collections.Counter(), collections.Counter({_diag(): 1}), set()
    )
    assert not new and sum(resolved.values()) == 1 and not touched


def test_ruff_duplicate_normalize_uses_multiplicity(tmp_path: Path) -> None:
    file = tmp_path / "src" / "example.py"
    file.parent.mkdir()
    file.write_text("import os\n")
    item = {
        "filename": str(file), "code": "F401", "message": "Unused import",
        "location": {"row": 1, "column": 1},
    }
    result = gate.normalize("ruff", [item, item], tmp_path)
    assert sum(result.values()) == 2 and len(result) == 1


def test_pyright_normalize_ignores_warning_but_retains_error(tmp_path: Path) -> None:
    file = tmp_path / "src" / "example.py"
    file.parent.mkdir()
    file.write_text("value = None\n")
    item = {
        "file": str(file), "severity": "error", "rule": "reportOptionalCall",
        "message": "Cannot call None",
        "range": {"start": {"line": 0, "character": 0}},
    }
    result = gate.normalize("pyright", {"generalDiagnostics": [
        item, {**item, "severity": "warning"},
    ]}, tmp_path)
    assert sum(result.values()) == 1


def test_diagnostic_outside_repo_is_fail_closed(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="outside repo"):
        gate.normalize("ruff", [{
            "filename": "/outside/forbidden.py", "code": "F401",
            "message": "issue", "location": {"row": 1},
        }], tmp_path)


def test_source_line_mutation_changes_fingerprint(tmp_path: Path) -> None:
    file = tmp_path / "src" / "example.py"
    file.parent.mkdir()
    file.write_text("import os\n")
    old = gate.normalize("ruff", [{
        "filename": str(file), "code": "F401", "message": "Unused import",
        "location": {"row": 1},
    }], tmp_path)
    file.write_text("import sys\n")
    current = gate.normalize("ruff", [{
        "filename": str(file), "code": "F401", "message": "Unused import",
        "location": {"row": 1},
    }], tmp_path)
    assert sum((current - old).values()) == 1


def test_baseline_duplicate_key_cannot_increase_debt() -> None:
    row = gate.serialize(collections.Counter({_diag(): 1}))[0]
    with pytest.raises(ValueError, match="duplicate baseline"):
        gate.deserialize([row, row])
    with pytest.raises(ValueError, match="invalid"):
        gate.deserialize([{**row, "count": 0}])


def _git(root: Path, *cmd: str) -> str:
    return subprocess.run(["git", *cmd], cwd=root, check=True, text=True, capture_output=True).stdout.strip()


def _temp_repo(tmp_path: Path) -> tuple[Path, dict[str, object]]:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.name", "R9 gate test")
    _git(tmp_path, "config", "user.email", "gate@example.invalid")
    (tmp_path / "marker.txt").write_text("frozen original\n")
    _git(tmp_path, "add", "marker.txt")
    _git(tmp_path, "commit", "-m", "origin")
    origin = _git(tmp_path, "rev-parse", "HEAD")
    baseline: dict[str, object] = {
        "schema": gate.SCHEMA, "origin_head": origin,
        "versions": {"ruff": "ruff 0.16.5", "pyright": "pyright 1.1.411"},
        "diagnostics": {"ruff": [], "pyright": []},
    }
    destination = tmp_path / gate.BASELINE_REL
    destination.parent.mkdir(parents=True)
    destination.write_text(json.dumps(baseline, sort_keys=True) + "\n")
    _git(tmp_path, "add", gate.BASELINE_REL)
    _git(tmp_path, "commit", "-m", "introduce frozen baseline")
    return destination, baseline


def test_frozen_baseline_is_validated_against_git_parent(tmp_path: Path) -> None:
    p, baseline = _temp_repo(tmp_path)
    gate.validate_baseline(tmp_path, baseline, p.read_bytes(), gate.TOOLS)


def test_baseline_ledger_rewrite_is_rejected(tmp_path: Path) -> None:
    p, baseline = _temp_repo(tmp_path)
    # Simulate the next commit after an independently reviewed introduction.
    # At initial bootstrap HEAD^ rightly has no ledger; at every successor
    # HEAD^ must have the exact same ledger bytes.
    (tmp_path / "next.txt").write_text("subsequent independent change\n")
    _git(tmp_path, "add", "next.txt")
    _git(tmp_path, "commit", "-m", "successor")
    modified = {**baseline, "versions": {"ruff": "untrusted", "pyright": "untrusted"}}
    raw = (json.dumps(modified, sort_keys=True) + "\n").encode()
    p.write_bytes(raw)
    with pytest.raises(ValueError, match="frozen historical debt ledger changed"):
        gate.validate_baseline(tmp_path, modified, raw, gate.TOOLS)


def test_frozen_diagnostics_json_is_strictly_complete(tmp_path: Path) -> None:
    p, baseline = _temp_repo(tmp_path)
    broken = {**baseline, "diagnostics": {"ruff": []}}
    with pytest.raises(ValueError, match="schema/tools"):
        gate.validate_baseline(tmp_path, broken, p.read_bytes(), gate.TOOLS)


def test_pinned_ledger_hash_rejects_silent_rebaseline(tmp_path: Path) -> None:
    p, baseline = _temp_repo(tmp_path)
    with pytest.raises(ValueError, match="SHA256 drift"):
        gate.validate_baseline(
            tmp_path, baseline, p.read_bytes(), gate.TOOLS, frozen_sha256="0" * 64,
        )


def test_changed_files_include_newly_added_code(tmp_path: Path) -> None:
    _temp_repo(tmp_path)
    path = tmp_path / "scripts" / "brand_new.py"
    path.parent.mkdir()
    path.write_text("value = 1\n")
    assert "scripts/brand_new.py" in gate.changed_python_paths(tmp_path)


def test_unwritable_analyzer_cache_env_does_not_crash_main(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1-1: an inherited read-only cache path must not surface as `runner crashed`.

    ruff exits 2 with "Failed to initialize cache" when RUFF_CACHE_DIR points at
    an unwritable path; before the fix that reached the top-level handler as
    `runner crashed`, hiding the real diagnostics.  main() now injects a private
    writable temp cache, so the same broken environment still yields the normal
    verdict (0 for an untouched tree).
    """
    monkeypatch.setenv("RUFF_CACHE_DIR", "/proc/nonexistent")
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "ruff"])
    assert gate.main() == 0


def test_analyzer_version_drift_reports_uv_sync_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        gate, "run_analyzer", lambda root, python, tool, cache_dir=None: ("ruff 0.0.0-bogus", collections.Counter())
    )
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "ruff"])
    with pytest.raises(ValueError, match="uv sync --frozen"):
        gate.main()


def _fake_wallclock_run(timeout_s: int, version_line: str):
    """Intercept the analyzer boundary; git/version plumbing stays real.

    R9 实证（Owner 01:50）：旧 mock 只拦 ``gate.subprocess.run``，而新分析器载体
    ``_run_analyzer_in_own_group`` 直接 ``Popen``——mock 失效后这些测试会**真跑全树
    pyright**（12 分钟 + PPID1 孤儿）。现返回 ``(run_mock, group_run_mock)``：
    version 探测仍经真实 ``subprocess.run`` 面（仅 ``--version`` 分支伪造），
    分析器 helper 调用立即抛 ``TimeoutExpired``（不派任何真进程）。
    """
    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):
        if len(cmd) > 1 and cmd[1] == "-m" and "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=version_line, stderr="")
        return real_run(cmd, *args, **kwargs)

    def fake_group_run(argv, *, cwd, env, timeout_s):
        raise subprocess.TimeoutExpired(argv, timeout_s)

    return fake_run, fake_group_run


def _install_wallclock_mocks(
    monkeypatch: pytest.MonkeyPatch, timeout_s: int, version_line: str
) -> None:
    fake_run, fake_group = _fake_wallclock_run(timeout_s, version_line)
    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    monkeypatch.setattr(gate, "_run_analyzer_in_own_group", fake_group)


def test_pyright_wallclock_timeout_is_advisory_not_blocking(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """D6: pyright 3600s 墙钟超限 → advisory 字段落 ratchet 报告 + stderr 警告 + 不拦截."""
    _install_wallclock_mocks(monkeypatch, 3600, "pyright 1.1.411\n")
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "pyright"])
    assert gate.main() == 0
    captured = capsys.readouterr()
    assert "pyright_wallclock_advisory" in captured.out
    assert "exceeded_3600s" in captured.out
    assert "count-ratchet 沿用既有 ledger" in captured.out
    assert "WARNING" in captured.err


def test_ruff_wallclock_timeout_stays_hard_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """D6: ruff 3600s 超时保持硬失败（TimeoutExpired 直通，不走 advisory）."""
    _install_wallclock_mocks(monkeypatch, 3600, "ruff 0.16.5\n")
    monkeypatch.setattr(sys, "argv", ["check_static_diagnostics.py", "--tool", "ruff"])
    with pytest.raises(subprocess.TimeoutExpired) as excinfo:
        gate.main()
    assert excinfo.value.timeout == 3600
    assert "pyright_wallclock_advisory" not in capsys.readouterr().out


def test_run_analyzer_pyright_timeout_maps_to_advisory_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_wallclock_mocks(monkeypatch, 3600, "pyright 1.1.411\n")
    with pytest.raises(gate.AnalyzerWallclockExceededError) as excinfo:
        gate.run_analyzer(tmp_path, sys.executable, "pyright")
    assert "exceeded_3600s" in excinfo.value.advisory
    assert "本 run 无 pyright 诊断数据" in excinfo.value.advisory


def test_run_analyzer_ruff_timeout_propagates_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_wallclock_mocks(monkeypatch, 3600, "ruff 0.16.5\n")
    with pytest.raises(subprocess.TimeoutExpired) as excinfo:
        gate.run_analyzer(tmp_path, sys.executable, "ruff")
    assert excinfo.value.timeout == 3600


def test_pyright_wallclock_advisory_denies_release_qualification(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """D6 收口（2026-10-22）: --require-complete 下 advisory 不得冒充资格 → exit 3.

    发布门禁此前与开发门禁同用 exit 0，导致「类型检查没跑完」与「类型检查通过」
    在退出码上不可区分。本用例锁定：① status=unknown 机器可读态必现；
    ② 带 --require-complete 时 exit 3（资格不成立）；③ 不得出现 status=complete。
    """
    _install_wallclock_mocks(monkeypatch, 3600, "pyright 1.1.411\n")
    monkeypatch.setattr(
        sys,
        "argv",
        ["check_static_diagnostics.py", "--tool", "pyright", "--require-complete"],
    )
    assert gate.main() == 3
    captured = capsys.readouterr()
    assert "status=unknown" in captured.out
    assert "reason=wallclock_advisory" in captured.out
    assert "status=complete" not in captured.out
    assert "--require-complete" in captured.err

@pytest.mark.parametrize("base_source", ["explicit", "tracking", "github_push", "github_pull_request"])
def test_delivery_range_keeps_code_before_trailing_docs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_source: str,
) -> None:
    _temp_repo(tmp_path)
    base = _git(tmp_path, "rev-parse", "HEAD")
    for name in ("first", "second"):
        path = tmp_path / "src" / f"{name}.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text("value = 1\n")
        _git(tmp_path, "add", str(path.relative_to(tmp_path)))
        _git(tmp_path, "commit", "-m", name)
    (tmp_path / "note.md").write_text("delivery notes\n")
    _git(tmp_path, "add", "note.md")
    _git(tmp_path, "commit", "-m", "documentation")
    head = _git(tmp_path, "rev-parse", "HEAD")
    if base_source == "tracking":
        _git(tmp_path, "update-ref", "refs/remotes/origin/main", base)
    if base_source == "github_push":
        event = tmp_path / "event.json"
        event.write_text(json.dumps({"ref": "refs/heads/main", "before": base, "after": head}))
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
        monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
        monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    if base_source == "github_pull_request":
        event = tmp_path / "event.json"
        event.write_text(json.dumps({"pull_request": {"base": {"sha": base}}}))
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
        monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
        monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
        monkeypatch.setenv("GITHUB_SHA", head)
    paths = gate.changed_python_paths(
        tmp_path, **({"base": base} if base_source == "explicit" else {})
    )
    assert paths == {"src/first.py", "src/second.py"}


def test_delivery_range_rejects_nonancestor_base(tmp_path: Path) -> None:
    _temp_repo(tmp_path)
    main = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "checkout", "-b", "unrelated")
    (tmp_path / "other.md").write_text("other\n")
    _git(tmp_path, "add", "other.md")
    _git(tmp_path, "commit", "-m", "unrelated")
    unrelated = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "checkout", "main")
    assert _git(tmp_path, "rev-parse", "HEAD") == main
    with pytest.raises(ValueError, match="ancestor"):
        gate.changed_python_paths(tmp_path, base=unrelated)


def test_delivery_range_rejects_mismatched_push_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _temp_repo(tmp_path)
    head = _git(tmp_path, "rev-parse", "HEAD")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"ref": "refs/heads/main", "before": head, "after": "0" * 40}))
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    with pytest.raises(ValueError, match="identity"):
        gate.changed_python_paths(tmp_path)


@pytest.mark.parametrize("annotated", [False, True])
def test_delivery_range_accepts_lightweight_or_annotated_tag_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, annotated: bool,
) -> None:
    _temp_repo(tmp_path)
    base = _git(tmp_path, "rev-parse", "HEAD")
    new_file = tmp_path / "src" / "release_fix.py"
    new_file.parent.mkdir(exist_ok=True)
    new_file.write_text("value = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "src/release_fix.py")
    _git(tmp_path, "commit", "-m", "release")
    head = _git(tmp_path, "rev-parse", "HEAD")
    if annotated:
        _git(tmp_path, "tag", "-a", "v-test", "-m", "release")
    else:
        _git(tmp_path, "tag", "v-test")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({
        "ref": "refs/tags/v-test", "after": _git(tmp_path, "rev-parse", "refs/tags/v-test"),
        "before": "0" * 40,
    }), encoding="utf-8")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", base)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_REF", "refs/tags/v-test")

    assert gate.changed_python_paths(tmp_path) == {"src/release_fix.py"}
    assert _git(tmp_path, "rev-parse", "HEAD") == head


def test_tag_push_rejects_mismatched_event_object(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _temp_repo(tmp_path)
    _git(tmp_path, "tag", "-a", "v-test", "-m", "release")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({
        "ref": "refs/tags/v-test", "after": "0" * 40,
        "before": "0" * 40,
    }), encoding="utf-8")
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_REF", "refs/tags/v-test")

    with pytest.raises(ValueError, match="tag push identity"):
        gate.changed_python_paths(tmp_path)


def test_tag_push_rejects_runner_ref_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _temp_repo(tmp_path)
    _git(tmp_path, "tag", "v-test")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({
        "ref": "refs/tags/v-test", "after": _git(tmp_path, "rev-parse", "HEAD"),
        "before": "0" * 40,
    }), encoding="utf-8")
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_REF", "refs/tags/wrong-tag")

    with pytest.raises(ValueError, match="runner ref"):
        gate.changed_python_paths(tmp_path)

def test_delivery_range_cannot_override_ci_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _temp_repo(tmp_path)
    head = _git(tmp_path, "rev-parse", "HEAD")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"before": head, "after": head}))
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    with pytest.raises(ValueError, match="explicit override"):
        gate.changed_python_paths(tmp_path, base=head)


def test_pr_delivery_range_uses_merge_base_after_target_advances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _temp_repo(tmp_path)
    _git(tmp_path, "checkout", "-b", "feature")
    path = tmp_path / "src" / "feature.py"
    path.parent.mkdir()
    path.write_text("value = 1\n")
    _git(tmp_path, "add", "src/feature.py")
    _git(tmp_path, "commit", "-m", "feature")
    head = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "checkout", "main")
    target = tmp_path / "src" / "target.py"
    target.parent.mkdir(exist_ok=True)
    target.write_text("target = 1\n")
    _git(tmp_path, "add", "src/target.py")
    _git(tmp_path, "commit", "-m", "target advanced")
    base = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "checkout", "feature")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"base": {"sha": base}}}))
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_SHA", head)
    assert gate.changed_python_paths(tmp_path) == {"src/feature.py"}


@pytest.mark.parametrize("body", ["{broken", "[]", '{"pull_request": {}}'])
def test_invalid_pr_delivery_event_has_actionable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str,
) -> None:
    _temp_repo(tmp_path)
    event = tmp_path / "event.json"
    event.write_text(body)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_SHA", _git(tmp_path, "rev-parse", "HEAD"))
    with pytest.raises(ValueError, match="GitHub delivery event"):
        gate.changed_python_paths(tmp_path)
