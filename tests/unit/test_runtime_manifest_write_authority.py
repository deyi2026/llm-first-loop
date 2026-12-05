"""runtime manifest 写入授权（V12-C3 P0：隔离实例污染生产身份）.

事故事实（2026-12-04 22:08:43，本机实证）：候选 web 实例 runtime root 误指生产，
identity_ok=false / identity_mode=shadow 仍覆盖了生产
data/runtime/runtime_manifest.web.json 与 runtime_manifest.json；两文件记录
已死 pid 50951、identity_ok=false、shadow，而生产 pid 88051 仍活、/health ok。

本文件只用临时隔离目录 + 受控假进程（真实 spawn/kill 的子进程）为事实，
覆盖：事故复现、存活生产不被覆盖、正常受管重启、双根、未知身份、并发、
symlink/路径边界、/health 可观测性。绝不启动任何会碰生产的服务。
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from llm_loop.runtime import manifest as manifest_mod
from llm_loop.runtime.identity import compute_identity
from llm_loop.runtime.manifest import (
    build_manifest,
    health_identity,
    write_manifest,
)
from llm_loop.runtime.resolver import resolve_effective

# ---------- 受控假进程（真实 liveness 事实，不伪造 ps） ----------


def _spawn(tag: str) -> subprocess.Popen:
    """真实子进程；tag 进 argv，使 ps -o command= 能判定进程族。"""
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)", tag],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _dead_pid() -> int:
    proc = _spawn("llm_loop.web")
    proc.kill()
    proc.wait(timeout=10)
    return proc.pid


def _ps_available() -> bool:
    try:
        subprocess.run(
            ["ps", "-o", "command=", "-p", str(os.getpid())],
            capture_output=True, text=True, timeout=5, check=True,
        )
    except Exception:
        return False
    return True


# ---------- 假生产根 ----------


def _mk_managed_root(tmp_path: Path, *, holder_pid: int, identity_ok: bool = True):
    root = tmp_path / "prod"
    data = root / "data"
    rt = data / "runtime"
    rt.mkdir(parents=True)
    code_root = tmp_path / "releases" / "18e30d78"
    (code_root / "src" / "llm_loop").mkdir(parents=True)
    (rt / "managed_service_deployment.json").write_text(
        json.dumps({
            "schema": "managed-service-deployment/v1",
            "deployment_id": "deploy-test",
            "generation": 488,
            "git_head": "18e30d78",
            "code_root": str(code_root),
            "runtime_root": str(root),
        }),
        encoding="utf-8",
    )
    prod = {
        "service": "web",
        "pid": holder_pid,
        "started_at": "2026-12-04T16:00:00+08:00",
        "workspace_root": str(code_root),
        "runtime_root": str(root),
        "data_dir": str(data),
        "llm_loop_module": str(code_root / "src" / "llm_loop" / "__init__.py"),
        "identity_ok": identity_ok,
        "identity_mode": "enforce",
    }
    for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
        (rt / name).write_text(json.dumps(prod), encoding="utf-8")
    return root, data, rt, code_root, prod


def _bytes(rt: Path) -> dict[str, bytes]:
    return {
        name: (rt / name).read_bytes()
        for name in ("runtime_manifest.json", "runtime_manifest.web.json")
    }


def _candidate(tmp_path: Path, data: Path, code_root: Path, **over) -> dict:
    cand_root = tmp_path / "candidate"
    m = {
        "service": "web",
        "pid": os.getpid(),
        "started_at": "2026-12-04T22:08:43+08:00",
        "workspace_root": str(code_root),
        "runtime_root": str(cand_root),
        "data_dir": str(data),
        "llm_loop_module": str(cand_root / "src" / "llm_loop" / "__init__.py"),
        "identity_ok": False,
        "identity_mode": "shadow",
    }
    m.update(over)
    return m


# ---------- 事故复现 ----------


def test_incident_isolated_candidate_cannot_overwrite_live_production(tmp_path):
    """事故复现：identity_ok=false 的隔离候选不得覆盖存活生产的两个 manifest。"""
    holder = _spawn("llm_loop.web")
    try:
        root, data, rt, code_root, _prod = _mk_managed_root(tmp_path, holder_pid=holder.pid)
        before = _bytes(rt)
        out = write_manifest(_candidate(tmp_path, data, code_root), data)
        assert out is None, "未授权写入者必须被拒绝（明确只读，不返回落盘路径）"
        assert _bytes(rt) == before, "生产身份文件字节必须完全不变"
    finally:
        holder.kill()
        holder.wait(timeout=10)


def test_shadow_mode_cannot_authorize_write_in_managed_root(tmp_path):
    """shadow 只是诊断：managed root 内 identity_ok 非 True 一律拒写。"""
    root, data, rt, code_root, _ = _mk_managed_root(tmp_path, holder_pid=_dead_pid())
    before = _bytes(rt)
    for identity_ok in (False, None, "true"):
        m = _candidate(tmp_path, data, code_root, identity_ok=identity_ok)
        if identity_ok is None:
            m.pop("identity_ok")
        assert write_manifest(m, data) is None
        assert _bytes(rt) == before


def test_identity_not_ok_denied_over_verified_claim_without_deployment(tmp_path):
    """无受管记录的 root：已被 identity_ok=true 认领后，identity 未通过者不得接管。"""
    rt = tmp_path / "data" / "runtime"
    rt.mkdir(parents=True)
    claim = {
        "service": "web", "pid": _dead_pid(), "identity_ok": True,
        "identity_mode": "enforce", "workspace_root": str(tmp_path / "rel"),
    }
    for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
        (rt / name).write_text(json.dumps(claim), encoding="utf-8")
    before = _bytes(rt)
    out = write_manifest(
        {"service": "web", "pid": os.getpid(), "identity_ok": False,
         "identity_mode": "shadow", "workspace_root": str(tmp_path / "cand")},
        tmp_path / "data",
    )
    assert out is None
    assert _bytes(rt) == before


# ---------- 存活生产不被覆盖 / 探测不确定性 fail-closed ----------


def test_live_same_service_holder_blocks_both_files(tmp_path):
    """存活同服务持有者 → specific 与 merged 两个文件都不得被覆盖。"""
    holder = _spawn("llm_loop.web")
    try:
        data = tmp_path / "data"
        rt = data / "runtime"
        rt.mkdir(parents=True)
        live = {"service": "web", "pid": holder.pid, "identity_ok": True}
        for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
            (rt / name).write_text(json.dumps(live), encoding="utf-8")
        before = _bytes(rt)
        out = write_manifest(
            {"service": "web", "pid": os.getpid(), "identity_ok": True,
             "workspace_root": str(tmp_path / "other")},
            data,
        )
        assert out is None
        assert _bytes(rt) == before
    finally:
        holder.kill()
        holder.wait(timeout=10)


def test_indeterminate_pid_probe_denies_write(tmp_path, monkeypatch):
    """liveness 不可判定 → fail-closed 拒写（历史 fail-open 是本次事故放大器）。"""
    data = tmp_path / "data"
    rt = data / "runtime"
    rt.mkdir(parents=True)
    live = {"service": "web", "pid": 4194303, "identity_ok": True}
    for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
        (rt / name).write_text(json.dumps(live), encoding="utf-8")
    before = _bytes(rt)

    def _boom(*_a, **_k):
        raise OSError("pid probe unavailable")

    monkeypatch.setattr(manifest_mod.os, "kill", _boom)
    assert write_manifest(
        {"service": "web", "pid": os.getpid(), "identity_ok": True}, data
    ) is None
    assert _bytes(rt) == before


def test_dead_holder_allows_authorized_overwrite(tmp_path):
    """旧持有者已死 + 写入者身份通过 → 正常覆盖（真实重启路径不被误拦）。"""
    data = tmp_path / "data"
    rt = data / "runtime"
    rt.mkdir(parents=True)
    old = {"service": "web", "pid": _dead_pid(), "identity_ok": True}
    for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
        (rt / name).write_text(json.dumps(old), encoding="utf-8")
    new = {"service": "web", "pid": os.getpid(), "identity_ok": True,
           "workspace_root": str(tmp_path / "rel")}
    out = write_manifest(new, data)
    assert out is not None and out.is_file()
    for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
        assert json.loads((rt / name).read_text(encoding="utf-8"))["pid"] == os.getpid()


def test_cross_service_last_writer_still_allowed(tmp_path):
    """merged 文件的跨服务 last-writer 语义保留（feishu 不得被 web 持有者挡住）。"""
    holder = _spawn("llm_loop.web")
    try:
        data = tmp_path / "data"
        rt = data / "runtime"
        rt.mkdir(parents=True)
        (rt / "runtime_manifest.json").write_text(
            json.dumps({"service": "web", "pid": holder.pid, "identity_ok": True}),
            encoding="utf-8",
        )
        out = write_manifest(
            {"service": "feishu", "pid": os.getpid(), "identity_ok": True}, data
        )
        assert out is not None and out.is_file()
        assert json.loads((rt / "runtime_manifest.json").read_text())["service"] == "feishu"
        assert json.loads((rt / "runtime_manifest.feishu.json").read_text())["pid"] == os.getpid()
    finally:
        holder.kill()
        holder.wait(timeout=10)


@pytest.mark.skipif(not _ps_available(), reason="ps 不可用：进程族不可判定，按 fail-closed 处理")
def test_pid_reused_by_unrelated_process_allows_overwrite(tmp_path):
    """pid 复用给非 llm_loop 进程 → 放行（不因无关进程自锁）。"""
    other = _spawn("cfprefsd-agent")
    try:
        data = tmp_path / "data"
        rt = data / "runtime"
        rt.mkdir(parents=True)
        for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
            (rt / name).write_text(
                json.dumps({"service": "web", "pid": other.pid, "identity_ok": True}),
                encoding="utf-8",
            )
        out = write_manifest(
            {"service": "web", "pid": os.getpid(), "identity_ok": True}, data
        )
        assert out is not None and out.is_file()
    finally:
        other.kill()
        other.wait(timeout=10)


# ---------- 合法受管重启 / 双根 ----------


def test_managed_restart_allowed(tmp_path):
    root, data, rt, code_root, _ = _mk_managed_root(tmp_path, holder_pid=_dead_pid())
    new = {
        "service": "web", "pid": os.getpid(),
        "workspace_root": str(code_root), "runtime_root": str(root),
        "data_dir": str(data), "identity_ok": True, "identity_mode": "enforce",
    }
    out = write_manifest(new, data)
    assert out is not None and out.is_file()
    for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
        assert json.loads((rt / name).read_text())["pid"] == os.getpid()


def test_managed_dual_root_allowed(tmp_path):
    """双根：source worktree != code_root，但 runtime_root 命中受管 runtime_root → 放行。"""
    root, data, rt, code_root, _ = _mk_managed_root(tmp_path, holder_pid=_dead_pid())
    canary = tmp_path / "canary-src"
    new = {
        "service": "web", "pid": os.getpid(),
        "workspace_root": str(canary), "runtime_root": str(root),
        "data_dir": str(data), "identity_ok": True, "identity_mode": "enforce",
    }
    out = write_manifest(new, data)
    assert out is not None and out.is_file()


def test_managed_binding_mismatch_denied_even_when_holder_dead(tmp_path):
    """生产已死也不能被外来 code root 接管身份（受管绑定是唯一授权来源）。"""
    root, data, rt, code_root, _ = _mk_managed_root(tmp_path, holder_pid=_dead_pid())
    before = _bytes(rt)
    foreign = {
        "service": "web", "pid": os.getpid(),
        "workspace_root": str(tmp_path / "foreign"), "runtime_root": str(tmp_path / "foreign"),
        "data_dir": str(data), "identity_ok": True, "identity_mode": "enforce",
    }
    assert write_manifest(foreign, data) is None
    assert _bytes(rt) == before


# ---------- 并发 / symlink 边界 ----------


def test_specific_tmp_name_is_pid_qualified(tmp_path, monkeypatch):
    """specific tmp 必须按写入方 pid 命名（固定名 tmp 会互踩）。"""
    data = tmp_path / "data"
    seen: list[str] = []
    orig = Path.write_text

    def _record(self, *a, **k):
        if self.name.endswith(".tmp"):
            seen.append(self.name)
        return orig(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", _record)
    write_manifest({"service": "web", "pid": os.getpid(), "identity_ok": True}, data)
    specific_tmps = [n for n in seen if "runtime_manifest.web.json" in n]
    assert specific_tmps, f"未观察到 specific tmp：{seen}"
    assert all(f".{os.getpid()}." in n for n in specific_tmps), specific_tmps
    assert len(set(specific_tmps)) == len(specific_tmps), specific_tmps


def test_concurrent_same_service_writes_do_not_raise(tmp_path, monkeypatch):
    """两个同服务写入者并发：pid 限定 tmp → 不再 ENOENT/互踩。"""
    data = tmp_path / "data"
    (data / "runtime").mkdir(parents=True)
    barrier = threading.Barrier(2, timeout=10)
    orig = Path.write_text
    errors: list[BaseException] = []

    def _sync(self, *a, **k):
        result = orig(self, *a, **k)
        if "runtime_manifest.web.json" in self.name and self.name.endswith(".tmp"):
            with contextlib.suppress(Exception):
                barrier.wait()
        return result

    monkeypatch.setattr(Path, "write_text", _sync)

    def _writer(pid: int) -> None:
        try:
            write_manifest({"service": "web", "pid": pid, "identity_ok": True}, data)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(p,)) for p in (100001, 100002)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not errors, f"并发写入抛错：{errors!r}"
    leftovers = list((data / "runtime").glob("*.tmp"))
    assert not leftovers, f"残留 tmp：{leftovers}"


def test_symlinked_runtime_dir_denied(tmp_path):
    """data/runtime 是 symlink → 拒写，外部目标不得被触碰。"""
    outside = tmp_path / "outside"
    outside.mkdir(exist_ok=True)
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "runtime").symlink_to(outside, target_is_directory=True)
    out = write_manifest(
        {"service": "web", "pid": os.getpid(), "identity_ok": True}, data
    )
    assert out is None
    assert list(outside.iterdir()) == []


def test_symlinked_manifest_target_denied(tmp_path):
    """manifest 目标本身是 symlink → 拒写（不得穿透写外部文件）。"""
    data = tmp_path / "data"
    rt = data / "runtime"
    rt.mkdir(parents=True)
    victim = tmp_path / "victim.json"
    victim.write_text("{}", encoding="utf-8")
    (rt / "runtime_manifest.web.json").symlink_to(victim)
    out = write_manifest(
        {"service": "web", "pid": os.getpid(), "identity_ok": True}, data
    )
    assert out is None
    assert victim.read_text(encoding="utf-8") == "{}"


# ---------- /health 可观测性（第一次只读探测必须能看见污染） ----------


def test_health_identity_exposes_identity_and_pid_facts(tmp_path):
    data = tmp_path / "data"
    rt = data / "runtime"
    rt.mkdir(parents=True)
    polluted = {
        "service": "web", "pid": 50951, "started_at": "2026-12-04T22:08:43+08:00",
        "identity_ok": False, "identity_mode": "shadow",
    }
    (rt / "runtime_manifest.json").write_text(json.dumps(polluted), encoding="utf-8")
    ident = health_identity(data)
    assert ident["identity_ok"] is False
    assert ident["identity_mode"] == "shadow"
    assert ident["pid"] == 50951
    assert ident["started_at"] == "2026-12-04T22:08:43+08:00"


def test_build_manifest_records_runtime_root(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='t'\n", encoding="utf-8")
    (tmp_path / ".env").write_text("LLM_MODEL=glm/glm-5.3\n", encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "providers.json").write_text(
        json.dumps({"glm": {"base_url": "https://open.bigmodel.cn/x",
                            "models": {"glm-5.3": {"context": 1000}}}}),
        encoding="utf-8",
    )
    for key in ("DATA_DIR", "LFL_DATA_DIR", "LFL_RUNTIME_ROOT", "PYTHONPATH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("LFL_RUNTIME_ROOT", str(tmp_path / "ops"))
    report = compute_identity()
    ec = resolve_effective("web", workspace_root=tmp_path)
    m = build_manifest("web", ec, report)
    assert m["runtime_root"] == str((tmp_path / "ops").resolve())
