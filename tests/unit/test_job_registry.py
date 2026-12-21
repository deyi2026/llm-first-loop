"""DSH 借鉴 021（2026-08-17）: JobRegistry 并发上限 + 终态通知测试."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from llm_loop.tools.builtin.job_registry import JobLimitExceeded, JobRegistry


class _FakeProc:
    """模拟 subprocess: wait() 立即返回，exit_code 可配."""

    def __init__(self, exit_code: int = 0) -> None:
        self.returncode = exit_code
        self.stdout = None
        self.stderr = None

    def wait(self) -> int:
        return self.returncode


def _fresh_registry(monkeypatch, max_concurrent: int = 5, data_dir: Path | None = None) -> JobRegistry:
    """单例隔离: 重建实例 + 显式注入启动期并发上限."""
    JobRegistry._instance = None
    reg = JobRegistry.instance()
    reg.configure(event_store=None, data_dir=data_dir, max_concurrent=max_concurrent)
    reg._jobs.clear()  # 防历史 job 残留
    reg._seq = 0
    return reg


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["a\n", "\n", ""], ["[stdout] a", "[stdout] "]),
        ([b"abc\n", b"\n", b"\xff", b""], ["[stdout] abc", "[stdout] ", "[stdout] \ufffd"]),
        ([b""], []),
    ],
)
def test_pipe_reader_stops_at_first_eof(lines, expected):
    # A second read after EOF raises immediately, even with a broken reader.
    class Pipe:
        def __init__(self):
            self.remaining = iter(lines)

        def readline(self):
            return next(self.remaining)

    reg = JobRegistry()
    job_id = reg.create(_FakeProc(), "pipe")
    reg._read_stream(job_id, Pipe(), "stdout")
    job = reg.get(job_id)
    assert job and job.output == expected


# ── 建议 B: owner 并发上限 ──
def test_create_rejects_over_limit(monkeypatch):
    reg = _fresh_registry(monkeypatch, max_concurrent=2)
    assert reg.create(_FakeProc(), "cmd1") == "job-1"
    assert reg.create(_FakeProc(), "cmd2") == "job-2"
    with pytest.raises(JobLimitExceeded):
        reg.create(_FakeProc(), "cmd3")
    assert reg.active_count() == 2


def test_limit_freed_after_completion(monkeypatch):
    reg = _fresh_registry(monkeypatch, max_concurrent=1)
    job_id = reg.create(_FakeProc(exit_code=0), "cmd1")
    # 手动置为完成（模拟 watcher 标记）→ 配额释放
    entry = reg.get(job_id)
    with entry._lock:
        entry.done = True
        entry.exit_code = 0
    assert reg.active_count() == 0
    assert reg.create(_FakeProc(), "cmd2") == "job-2"


def test_limit_freed_after_kill(monkeypatch):
    reg = _fresh_registry(monkeypatch, max_concurrent=1)
    job_id = reg.create(_FakeProc(), "cmd1")
    entry = reg.get(job_id)
    with entry._lock:
        entry.killed = True
    assert reg.active_count() == 0
    assert reg.create(_FakeProc(), "cmd2") == "job-2"


# ── 建议 A: 终态通知写入 interop inbox ──
def test_watcher_notifies_completed(tmp_path, monkeypatch):
    """正常完成(exit=0) → inbox 出现 [任务完成] completed 通知."""
    reg = _fresh_registry(monkeypatch, data_dir=tmp_path)
    job_id = reg.create(_FakeProc(exit_code=0), "echo ok")
    reg.start_readers(job_id)
    _wait_for(lambda: _inbox_files(tmp_path) != [], timeout=10)
    files = _inbox_files(tmp_path)
    assert len(files) == 1
    msg = json.loads(files[0].read_text(encoding="utf-8"))
    assert msg["from"] == "job-registry"
    assert msg["topic"] == "notify"
    assert msg["status"] == "pending"
    assert msg["ref"] == job_id
    assert "[任务完成]" in msg["body"]
    assert "completed" in msg["body"] and "exit=0" in msg["body"]
    assert job_id in msg["body"]


def test_watcher_notifies_failed(tmp_path, monkeypatch):
    """失败(exit=1) → [任务完成] failed 通知."""
    reg = _fresh_registry(monkeypatch, data_dir=tmp_path)
    job_id = reg.create(_FakeProc(exit_code=1), "boom")
    reg.start_readers(job_id)
    _wait_for(lambda: _inbox_files(tmp_path) != [], timeout=10)
    msg = json.loads(_inbox_files(tmp_path)[0].read_text(encoding="utf-8"))
    assert "failed" in msg["body"] and "exit=1" in msg["body"]


def test_watcher_notifies_killed(tmp_path, monkeypatch):
    """killed 终态 → [任务完成] killed 通知（kill 由 job_kill 置位，watcher 兜底通知）."""
    reg = _fresh_registry(monkeypatch, data_dir=tmp_path)
    job_id = reg.create(_FakeProc(exit_code=-15), "sleep 100")
    entry = reg.get(job_id)
    with entry._lock:
        entry.killed = True  # 模拟 job_kill 已置 killed
    reg.start_readers(job_id)
    _wait_for(lambda: _inbox_files(tmp_path) != [], timeout=10)
    msg = json.loads(_inbox_files(tmp_path)[0].read_text(encoding="utf-8"))
    assert "killed" in msg["body"]


def test_watcher_notifies_killed_publishes_inbox_file_atomically(tmp_path, monkeypatch):
    """inbox 读方只应看到完整 JSON（2026-12-21 CI：write_text 空文件窗口 → JSONDecodeError）."""
    from llm_loop.tools.builtin import job_registry as job_registry_module

    reg = _fresh_registry(monkeypatch, data_dir=tmp_path)
    job_id = reg.create(_FakeProc(exit_code=-15), "sleep 100")
    entry = reg.get(job_id)
    with entry._lock:
        entry.killed = True
    inbox = tmp_path / "interop" / "lfl_to_dsh" / "pending"
    original_replace = job_registry_module.os.replace
    published: list[dict] = []

    def spy_replace(src, dst):
        src_path, dst_path = Path(src), Path(dst)
        if inbox in dst_path.parents:
            assert dst_path.suffix == ".json" and not dst_path.exists()
            assert src_path.parent == inbox and src_path.name.endswith(".tmp")
            published.append(json.loads(src_path.read_text(encoding="utf-8")))
        return original_replace(src, dst)

    monkeypatch.setattr(job_registry_module.os, "replace", spy_replace)
    reg.start_readers(job_id)
    _wait_for(lambda: _inbox_files(tmp_path) != [], timeout=10)
    msg = json.loads(_inbox_files(tmp_path)[0].read_text(encoding="utf-8"))
    assert "killed" in msg["body"]
    assert len(published) == 1 and "killed" in published[0]["body"]
    assert list(inbox.glob("*.tmp")) == []


def test_notify_fail_open_no_inbox_dir(tmp_path, monkeypatch, caplog):
    """LFL_DATA_DIR 不可写 → 通知失败仅日志（fail-open），job 状态不受影响."""
    blocked = tmp_path / "blocked"
    blocked.write_text("not-a-directory", encoding="utf-8")
    reg = _fresh_registry(monkeypatch, data_dir=blocked)
    job_id = reg.create(_FakeProc(exit_code=0), "cmd")
    reg.start_readers(job_id)
    _wait_for(lambda: reg.get(job_id).done, timeout=10)
    assert reg.get(job_id).done is True  # 状态标记不受通知失败影响
    assert blocked.is_file()  # fail-open 未改写绑定路径


# ── 辅助 ──
def _inbox_files(tmp_path: Path) -> list[Path]:
    base = tmp_path / "interop" / "lfl_to_dsh" / "pending"
    if not base.is_dir():
        return []
    return sorted(base.glob("*.json"))


def _wait_for(cond, timeout: float = 10.0, interval: float = 0.05) -> None:
    # 2026-09-19: observed once-failing on a slow CI runner
    # (test_watcher_notifies_failed); local 30/30 green. Watcher is a daemon
    # thread doing file I/O, so allow generous wall-clock budget instead of
    # asserting fast completion. Assertion content is unchanged.
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return
        time.sleep(interval)
    raise AssertionError(f"条件在 {timeout}s 内未满足")


# ── 会话头部任务列表（对齐 DSH Job List）：起止时间机械事实 ──
def test_snapshot_exposes_started_and_finished_mechanical_facts(monkeypatch):
    """started_at 在注册即落实；finished_at 只在 watcher 收敛终态时落实.

    这是纯机械生命周期事实（何时注册/何时观察到退出），供 UI 计算运行时长；
    不承载任何语义判断。wait() 阻塞到显式释放，保证 running 中间态可稳定断言。
    """
    import threading as _threading

    class _BlockingProc(_FakeProc):
        def __init__(self) -> None:
            super().__init__(exit_code=0)
            self._release = _threading.Event()

        def wait(self) -> int:
            self._release.wait(timeout=10)
            return self.returncode

    reg = _fresh_registry(monkeypatch)
    before = time.time()
    proc = _BlockingProc()
    job_id = reg.create(proc, "cmd-timing", session_id="s1")
    reg.start_readers(job_id)
    snap = reg.snapshot(job_id, session_id="s1")
    assert snap is not None
    assert snap["state"] == "running"
    assert isinstance(snap["started_at"], float)
    assert snap["started_at"] >= before - 1.0
    assert snap["finished_at"] is None

    proc._release.set()
    _wait_for(lambda: reg.snapshot(job_id, session_id="s1")["state"] != "running")
    settled = reg.snapshot(job_id, session_id="s1")
    assert settled["state"] == "completed"
    assert isinstance(settled["finished_at"], float)
    assert settled["finished_at"] >= settled["started_at"]
