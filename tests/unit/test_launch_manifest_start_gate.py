"""V12-C4：launch 的授权/隔离拒绝必须在任何 service 初始化前非零退出。

真实缺口（2026-12-04 独立源码复核 + 本机 RED 探针）：``authorize_manifest_write``
拒绝时 ``mf_path=None``，但 ``launch.main`` 随后仍 ``runpy.run_module(...)``——
"明确只读"只保护了 manifest，engine 仍会按自己的数据根写生产 data（探针实测
exit_code=0 且 llm_loop.web 已启动）。

本文件钉住：
  - 授权拒绝 / 实际 target 与 manifest 声明不一致 / target 未知 → 非零退出且服务绝不启动；
  - 合法受管（双根）启动不受影响（不误拦）；
  - 落盘失败（OSError / 无原因 None）≠ 授权拒绝：按 R3 fail-open 继续启动；
  - 写时授权翻转（TOCTOU）仍阻断启动；
  - ``--dry-run`` 保持只读零副作用。

隔离根一律写进 runtime root 的 .env（shell 导出的 DATA_DIR/LFL_DATA_DIR 会被
resolver 记入 ignored_shell_env，非权威）。全部事实来自临时目录；绝不启动任何
会碰生产的服务。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from llm_loop.runtime import launch as launch_mod
from llm_loop.runtime import manifest as manifest_mod
from llm_loop.runtime.manifest import (
    engine_data_root_warnings,
    engine_target_data_dir,
    engine_target_reasons,
    write_manifest,
    write_manifest_checked,
)

LANE_ROOT = Path(__file__).resolve().parents[2]
_ENV_HEAD = (
    "LLM_MODEL=glm/glm-5.3\n"
    "LLM_BASE_URL=http://127.0.0.1:9/v1\n"
    "LLM_API_KEY=fixture-placeholder\n"
)


# ---------- 事实构造 ----------


def _dead_pid() -> int:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)", "llm_loop.web"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    proc.kill()
    proc.wait(timeout=10)
    return proc.pid


def _write_env(root: Path, *, data_dir: Path | None = None,
               lfl_data_dir: Path | None = None) -> None:
    lines = [_ENV_HEAD]
    if data_dir is not None:
        lines.append(f"DATA_DIR={data_dir}\n")
    if lfl_data_dir is not None:
        lines.append(f"LFL_DATA_DIR={lfl_data_dir}\n")
    (root / ".env").write_text("".join(lines), encoding="utf-8")


def _managed_root(tmp_path: Path, *, holder_pid: int) -> tuple[Path, Path, Path]:
    """假生产根：受管部署记录 + 同服务身份文件（持有者已死）+ 权威数据根 .env。"""
    prod = tmp_path / "prod"
    data = prod / "data"
    rt = data / "runtime"
    rt.mkdir(parents=True)
    code_root = tmp_path / "releases" / "18e30d78"
    (code_root / "src" / "llm_loop").mkdir(parents=True)
    _write_env(prod, data_dir=data, lfl_data_dir=data)
    (rt / "managed_service_deployment.json").write_text(
        json.dumps({
            "schema": "managed-service-deployment/v1",
            "deployment_id": "deploy-test",
            "generation": 488,
            "git_head": "18e30d78",
            "code_root": str(code_root),
            "runtime_root": str(prod),
        }),
        encoding="utf-8",
    )
    record = {
        "service": "web", "pid": holder_pid, "identity_ok": True,
        "identity_mode": "enforce", "workspace_root": str(code_root),
        "runtime_root": str(prod), "data_dir": str(data),
    }
    for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
        (rt / name).write_text(json.dumps(record), encoding="utf-8")
    return prod, data, rt


def _snapshot(rt: Path) -> dict[str, bytes]:
    return {
        name: (rt / name).read_bytes()
        for name in ("runtime_manifest.json", "runtime_manifest.web.json")
    }


def _ops_root(tmp_path: Path, name: str = "ops", *, data_dir: Path | None = None,
              lfl_data_dir: Path | None = None) -> Path:
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    _write_env(root, data_dir=data_dir, lfl_data_dir=lfl_data_dir)
    return root


def _run_launch(monkeypatch, argv: list[str], *, workspace: Path, runtime_root: Path):
    """真实 launch.main；runpy 劫持记录"是否启动过 service"。"""
    # 冷启动事实（实测）：真实新服务进程在 F3 闸前**不加载** ``llm_loop.core.scheduler``
    # ——launch import + resolve_effective/check_identity/build_manifest/authorize/
    # engine_target 全链路后 ``sys.modules`` 仍无该模块。pytest 进程内若已加载**真实**
    # scheduler，其 import 时冻结根来自本进程 env（实测指向仓库 data），属测试污染而非
    # 真实启动事实，此处移除以还原冷启动；测试显式注入的冻结事实桩（SimpleNamespace，
    # 非 ModuleType）保留，供 materialized 分裂负例使用（不削弱门禁）。
    import types as _types

    loaded_scheduler = sys.modules.get("llm_loop.core.scheduler")
    if isinstance(loaded_scheduler, _types.ModuleType):
        monkeypatch.delitem(sys.modules, "llm_loop.core.scheduler", raising=False)
    started: list[str] = []
    monkeypatch.setattr(
        launch_mod.runpy, "run_module",
        lambda mod, run_name=None: started.append(str(mod)),
    )
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(workspace))
    monkeypatch.setenv("LFL_RUNTIME_ROOT", str(runtime_root))
    for key in ("DATA_DIR", "LFL_DATA_DIR", "LFL_ALLOW_RUNTIME_OVERRIDE",
                "RUNTIME_IDENTITY_MODE"):
        monkeypatch.delenv(key, raising=False)
    saved = dict(os.environ)
    try:
        rc = launch_mod.main(argv)
    finally:  # apply_to_environ 写进程环境，测试后恢复
        os.environ.clear()
        os.environ.update(saved)
    return rc, started


# ---------- 拒绝必须发生在 service 初始化之前 ----------


def test_authorization_denial_exits_nonzero_before_service_init(tmp_path, monkeypatch, capsys):
    _prod, data, rt = _managed_root(tmp_path, holder_pid=_dead_pid())
    before = _snapshot(rt)
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=tmp_path / "foreign",
        runtime_root=_ops_root(tmp_path, data_dir=data, lfl_data_dir=data),
    )
    assert rc != 0, "身份/隔离授权拒绝必须非零退出"
    assert started == [], "拒绝后不得初始化任何 service"
    assert _snapshot(rt) == before, "生产身份文件字节必须不变"
    assert not (data / "audit").exists(), "拒绝路径不得做 audit 写探测"
    assert "MANIFEST_WRITE_DENIED" in capsys.readouterr().err


def test_wrong_root_binding_denied_even_with_verified_identity(tmp_path, monkeypatch, capsys):
    """错根负例：identity 通过，但既非 code_root 也非 runtime_root → 拒启动。"""
    _prod, data, rt = _managed_root(tmp_path, holder_pid=_dead_pid())
    before = _snapshot(rt)
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, "foreign", data_dir=data, lfl_data_dir=data),
    )
    assert rc != 0
    assert started == []
    assert _snapshot(rt) == before
    assert "managed_binding_mismatch" in capsys.readouterr().err


def test_engine_target_mismatch_denied_before_service_init(tmp_path, monkeypatch, capsys):
    """实际 target 与 manifest 声明不一致：身份视图 ≠ 引擎视图 → 拒启动。"""
    fixture = tmp_path / "fx"
    fixture.mkdir()
    (fixture / "pyproject.toml").write_text("[project]\nname='t'\n", encoding="utf-8")
    _write_env(fixture)
    rc, started = _run_launch(monkeypatch, ["web"], workspace=fixture, runtime_root=fixture)
    assert rc != 0
    assert started == []
    assert not (fixture / "data" / "runtime").exists(), "声明根不得被写入"
    assert "engine_target_mismatch" in capsys.readouterr().err


def test_unknown_engine_target_denied(tmp_path, monkeypatch, capsys):
    """未知负例：引擎 target 不可判定 → fail-closed 拒启动。"""
    iso = tmp_path / "iso"
    iso.mkdir()
    monkeypatch.setattr(manifest_mod, "engine_target_data_dir", lambda env=None: None)
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, data_dir=iso, lfl_data_dir=iso),
    )
    assert rc != 0
    assert started == []
    assert "engine_target_unknown" in capsys.readouterr().err


def test_symlinked_runtime_dir_denied_before_service_init(tmp_path, monkeypatch):
    """链接负例：data/runtime 是 symlink → 拒启动，外部目标不被触碰。"""
    outside = tmp_path / "outside"
    outside.mkdir()
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)  # autouse isolated_data_dir 已建同名目录
    (data / "runtime").symlink_to(outside, target_is_directory=True)
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, data_dir=data, lfl_data_dir=data),
    )
    assert rc != 0
    assert started == []
    assert list(outside.iterdir()) == []


# ---------- 合法受管启动不误拦 ----------


def test_managed_dual_root_launch_starts_and_persists(tmp_path, monkeypatch):
    """受管双根合法绑定：runtime_root 命中受管 runtime_root → 正常启动并落盘。"""
    prod, data, rt = _managed_root(tmp_path, holder_pid=_dead_pid())
    rc, started = _run_launch(monkeypatch, ["web"], workspace=LANE_ROOT, runtime_root=prod)
    assert rc == 0
    assert started == ["llm_loop.web"]
    written = json.loads((rt / "runtime_manifest.web.json").read_text(encoding="utf-8"))
    assert written["pid"] == os.getpid()
    assert written["identity_ok"] is True
    assert written["data_dir"] == str(data.resolve())


def test_symlinked_data_dir_path_is_not_false_block(tmp_path, monkeypatch):
    """DATA_DIR 经 symlink 指向同一真实根 → 解析后一致，不得误拦。"""
    real = tmp_path / "real-data"
    (real / "runtime").mkdir(parents=True)
    link = tmp_path / "data-link"
    link.symlink_to(real, target_is_directory=True)
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, data_dir=link, lfl_data_dir=link),
    )
    assert rc == 0
    assert started == ["llm_loop.web"]
    assert (real / "runtime" / "runtime_manifest.web.json").is_file()


# ---------- 落盘故障 ≠ 授权拒绝 ----------


def test_persistence_failure_is_not_authorization_denial(tmp_path, monkeypatch, capsys):
    iso = tmp_path / "iso"
    iso.mkdir()

    def _boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(launch_mod, "write_manifest_checked", _boom)
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, data_dir=iso, lfl_data_dir=iso),
    )
    assert rc == 0, "观测落盘故障不得被当作授权拒绝"
    assert started == ["llm_loop.web"]
    err = capsys.readouterr().err
    assert "MANIFEST_WRITE_FAILED" in err
    assert "MANIFEST_WRITE_DENIED" not in err


def test_write_returning_none_without_reasons_is_not_denial(tmp_path, monkeypatch, capsys):
    iso = tmp_path / "iso"
    iso.mkdir()
    monkeypatch.setattr(launch_mod, "write_manifest_checked", lambda *_a, **_k: (None, []))
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, data_dir=iso, lfl_data_dir=iso),
    )
    assert rc == 0
    assert started == ["llm_loop.web"]
    err = capsys.readouterr().err
    assert "MANIFEST_NOT_PERSISTED" in err
    assert "MANIFEST_WRITE_DENIED" not in err


def test_write_time_denial_blocks_service_start(tmp_path, monkeypatch, capsys):
    """写时授权翻转（TOCTOU）：落盘被拒 → 仍不得启动服务。"""
    iso = tmp_path / "iso"
    iso.mkdir()
    monkeypatch.setattr(
        launch_mod, "write_manifest_checked",
        lambda *_a, **_k: (
            None,
            ["live_holder_conflict file=runtime_manifest.web.json pid=1 state=alive_llm_loop"],
        ),
    )
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, data_dir=iso, lfl_data_dir=iso),
    )
    assert rc != 0
    assert started == []
    assert "MANIFEST_WRITE_DENIED" in capsys.readouterr().err


# ---------- 只读探测入口保持零副作用 ----------


def test_dry_run_stays_read_only_on_denied_root(tmp_path, monkeypatch):
    _prod, data, rt = _managed_root(tmp_path, holder_pid=_dead_pid())
    before = _snapshot(rt)
    rc, started = _run_launch(
        monkeypatch, ["web", "--dry-run"],
        workspace=tmp_path / "foreign",
        runtime_root=_ops_root(tmp_path, data_dir=data, lfl_data_dir=data),
    )
    assert rc == 0
    assert started == []
    assert _snapshot(rt) == before
    assert not (data / "audit").exists()


# ---------- manifest 契约单元 ----------


def test_write_manifest_checked_splits_denial_from_persistence(tmp_path):
    prod, data, rt = _managed_root(tmp_path, holder_pid=_dead_pid())
    before = _snapshot(rt)
    denied = {
        "service": "web", "pid": os.getpid(), "identity_ok": False,
        "identity_mode": "shadow", "workspace_root": str(tmp_path / "foreign"),
        "runtime_root": str(tmp_path / "foreign"), "data_dir": str(data),
    }
    out, reasons = write_manifest_checked(denied, data)
    assert out is None and reasons, "授权拒绝必须带原因返回"
    assert _snapshot(rt) == before
    assert write_manifest(denied, data) is None, "既有 write_manifest 契约不变"

    allowed = dict(
        denied, identity_ok=True,
        workspace_root=str(tmp_path / "releases" / "18e30d78"),
        runtime_root=str(prod),
    )
    out, reasons = write_manifest_checked(allowed, data)
    assert out is not None and out.is_file() and reasons == []
    assert not list(rt.glob("*.tmp"))


def test_engine_target_helpers_contract(tmp_path, monkeypatch):
    iso = tmp_path / "iso"
    iso.mkdir()
    monkeypatch.setenv("DATA_DIR", str(iso))
    assert engine_target_data_dir() == iso.resolve()
    assert engine_target_reasons({"data_dir": str(iso)}) == []
    assert engine_target_reasons({"data_dir": str(tmp_path / "other")})
    # 无声明 → 无一致性主张可核（真实 build_manifest 必带 data_dir）
    assert engine_target_reasons({"service": "web"}) == []
    # LFL_DATA_DIR 写方视图：仅诊断，不阻断
    monkeypatch.setenv("LFL_DATA_DIR", str(tmp_path / "prod-data"))
    warns = engine_data_root_warnings({"data_dir": str(iso)})
    assert warns and any("lfl_data_dir" in w for w in warns)
    monkeypatch.setenv("LFL_DATA_DIR", str(iso))
    assert engine_data_root_warnings({"data_dir": str(iso)}) == []


def test_lfl_data_dir_divergence_denied_before_any_persistent_write(tmp_path, monkeypatch, capsys):
    """V12-C7：LFL_DATA_DIR 与声明根不一致 ⇒ F3 硬门拒启动，且先于 audit 探测/落盘。

    C5 探针实证：两道既有闸全 PASS 时，第二写方仍按 LFL_DATA_DIR 写生产 data。
    旧行为「只打诊断、不阻断」正是该缺口的入口；现与 web/checked 入口共用同一
    ``writer_root_gate``（不重复实现、不放宽）。
    """
    iso = tmp_path / "iso"
    iso.mkdir()
    prod_data = tmp_path / "prod-data"
    (prod_data / "runtime").mkdir(parents=True)
    probed: list[str] = []
    monkeypatch.setattr(launch_mod, "probe_audit_write",
                        lambda *a, **k: probed.append("audit"))
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, data_dir=iso, lfl_data_dir=prod_data),
    )
    assert rc == launch_mod.EXIT_TARGET_MISMATCH
    assert started == [], "F3 拒绝后不得初始化任何 service"
    assert probed == [], "F3 必须在 probe_audit_write 之前裁决"
    err = capsys.readouterr().err
    assert "WRITER_ROOT_SPLIT" in err
    assert "writer_root_mismatch view=lfl_data_dir_env" in err
    assert not (prod_data / "runtime" / "runtime_manifest.json").exists()
    assert not (iso / "audit").exists(), "拒绝路径不得做 audit 写探测"
    assert not (iso / "runtime" / "runtime_manifest.web.json").exists()


def test_materialized_scheduler_split_denied_in_launch(tmp_path, monkeypatch, capsys):
    """launch 与 web 共用同一 gate：已加载 scheduler 的**冻结**根分裂同样拒启动。"""
    import sys as _sys
    import types as _types

    iso = tmp_path / "iso"
    iso.mkdir()
    frozen = tmp_path / "frozen"
    frozen.mkdir()

    class ScheduleStore:  # 桩：只提供 import 时冻结的默认参数事实
        def __init__(self, path=frozen / "schedule.json"):
            self._path = path

    monkeypatch.setitem(
        _sys.modules, "llm_loop.core.scheduler",
        _types.SimpleNamespace(_SCHEDULE_PATH=frozen / "schedule.json",
                               ScheduleStore=ScheduleStore),
    )
    rc, started = _run_launch(
        monkeypatch, ["web"],
        workspace=LANE_ROOT,
        runtime_root=_ops_root(tmp_path, data_dir=iso, lfl_data_dir=iso),
    )
    assert rc == launch_mod.EXIT_TARGET_MISMATCH
    assert started == []
    err = capsys.readouterr().err
    assert "WRITER_ROOT_SPLIT" in err
    assert "scheduler_materialized_store" in err


def test_managed_bound_writer_root_split_is_diagnostic_only(tmp_path, monkeypatch, capsys):
    """受管绑定实例的写方根分裂只进诊断：不得误拦合法受管双根/升级入口。"""
    prod, data, rt = _managed_root(tmp_path, holder_pid=_dead_pid())
    other = tmp_path / "other-data"
    other.mkdir()
    _write_env(prod, data_dir=data, lfl_data_dir=other)
    rc, started = _run_launch(monkeypatch, ["web"], workspace=LANE_ROOT, runtime_root=prod)
    assert rc == 0, "受管绑定实例不得被无依据误拦"
    assert started == ["llm_loop.web"]
    err = capsys.readouterr().err
    assert "DATA_ROOT_SPLIT" in err
    assert "explicit_migration_required" in err
    assert "WRITER_ROOT_SPLIT" not in err
    assert not (other / "runtime").exists(), "诊断路径不得写入分裂根"


@pytest.mark.parametrize("service", ["feishu", "learning", "wecom"])
def test_denial_applies_to_every_service_entry(tmp_path, monkeypatch, service):
    """四个服务入口同一门禁：拒绝即不启动。"""
    _prod, data, rt = _managed_root(tmp_path, holder_pid=_dead_pid())
    before = _snapshot(rt)
    rc, started = _run_launch(
        monkeypatch, [service],
        workspace=tmp_path / "foreign",
        runtime_root=_ops_root(tmp_path, data_dir=data, lfl_data_dir=data),
    )
    assert rc != 0
    assert started == []
    assert _snapshot(rt) == before
