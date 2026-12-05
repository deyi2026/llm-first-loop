"""V12-B6：Web 启动隔离闸的正/负例（全部在临时目录；**不启动任何实例、不碰生产数据**）。

只调用纯只读函数 ``verify_startup_isolation``：不写 manifest、不建 engine、不起服务。
生产路径只作为「被拒绝的目标」出现在断言里，从不写入。
"""

from __future__ import annotations

from pathlib import Path

import pytest

import llm_loop
from llm_loop.web.runtime_isolation import (
    StartupIsolationError,
    enforce_startup_isolation,
    verify_startup_isolation,
)

_REPO = Path(__file__).resolve().parents[2]


@pytest.fixture()
def sidecar_module_identity(monkeypatch):
    """把 identity 的「加载模块路径」事实指向 sidecar/src（不移动真实包）。"""

    def _apply(sidecar: Path) -> None:
        target = sidecar / "src" / "llm_loop" / "__init__.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")
        monkeypatch.setattr(llm_loop, "__file__", str(target))

    return _apply


def _fake_linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """构造 primary + linked sidecar 的最小 git 布局（不执行 git 命令）。"""

    primary = tmp_path / "primary"
    (primary / ".git").mkdir(parents=True)
    (primary / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (primary / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    sidecar = tmp_path / "sidecar"
    gitdir = primary / ".git" / "worktrees" / "sidecar"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    (gitdir / "HEAD").write_text("ref: refs/heads/side\n", encoding="utf-8")
    sidecar.mkdir()
    (sidecar / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    return primary, sidecar


# ── 正例：隔离 runtime + 显式隔离 data + 同根 env ────────────────────────────


def test_isolated_temp_runtime_and_data_pass_without_any_write(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    data = tmp_path / "iso-data"
    env_file = runtime / ".env"
    env_file.write_text("WEB_PORT=8999\n", encoding="utf-8")
    result = verify_startup_isolation(
        cwd=runtime,
        env={"DATA_DIR": str(data), "LFL_RUNTIME_ROOT": str(runtime)},
        workspace_root=_REPO,
        env_file=env_file,
        settings_data_dir=data,
    )
    assert result["ok"] is True, result["reasons"]
    assert result["facts"]["data_dir_auto_rebind"] is False
    assert result["facts"]["runtime_root"] == str(runtime.resolve())
    # 纯只读：目标 data 目录未被创建（没有任何写盘副作用）。
    assert not data.exists()


def test_managed_dual_root_with_binding_record_is_allowed(tmp_path, sidecar_module_identity):
    primary, sidecar = _fake_linked_worktree(tmp_path)
    sidecar_module_identity(sidecar)
    prod_data = primary / "data"
    (prod_data / "runtime").mkdir(parents=True)
    (prod_data / "runtime" / "managed_service_deployment.json").write_text(
        f'{{"code_root": "{sidecar}", "runtime_root": "{sidecar}"}}',
        encoding="utf-8",
    )
    result = verify_startup_isolation(
        cwd=sidecar,
        env={"DATA_DIR": str(prod_data), "LFL_RUNTIME_ROOT": str(sidecar)},
        workspace_root=sidecar,
        env_file=None,
        settings_data_dir=prod_data,
    )
    # 受管部署记录绑定本进程 code_root/runtime_root → 合法受管双根（不新增门槛）。
    assert result["ok"] is True, result["reasons"]
    assert result["facts"]["production_root"] == str(primary.resolve())


# ── 负例：静默重绑 / 跨根生产数据 / 链接混用 / 配置混用 / 未知 ────────────────


def test_sidecar_without_explicit_data_dir_is_rejected_for_silent_rebind(
    tmp_path, sidecar_module_identity
):
    primary, sidecar = _fake_linked_worktree(tmp_path)
    sidecar_module_identity(sidecar)
    result = verify_startup_isolation(
        cwd=sidecar,
        env={"LFL_RUNTIME_ROOT": str(sidecar)},
        workspace_root=sidecar,
    )
    assert result["ok"] is False
    assert any(r.startswith("data_dir_auto_rebind") for r in result["reasons"]), result["reasons"]
    # 被拒绝的目标是主工作树数据（生产）；本测试从不写入它。
    assert result["facts"]["data_dir"] == str((primary / "data").resolve())
    assert not (primary / "data").exists()


def test_sidecar_pointing_at_production_data_without_binding_is_rejected(
    tmp_path, sidecar_module_identity
):
    primary, sidecar = _fake_linked_worktree(tmp_path)
    sidecar_module_identity(sidecar)
    prod_data = primary / "data"
    prod_data.mkdir()
    result = verify_startup_isolation(
        cwd=sidecar,
        env={"DATA_DIR": str(prod_data), "LFL_RUNTIME_ROOT": str(sidecar)},
        workspace_root=sidecar,
        settings_data_dir=prod_data,
    )
    assert result["ok"] is False
    assert any(
        r.startswith("data_dir_inside_production_root_without_managed_binding")
        for r in result["reasons"]
    ), result["reasons"]
    assert list(prod_data.iterdir()) == []  # 零副作用


def test_data_dir_symlink_is_rejected(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    real = tmp_path / "real-data"
    real.mkdir()
    link = tmp_path / "data-link"
    link.symlink_to(real, target_is_directory=True)
    result = verify_startup_isolation(
        cwd=runtime,
        env={"DATA_DIR": str(link), "LFL_RUNTIME_ROOT": str(runtime)},
        workspace_root=_REPO,
    )
    assert result["ok"] is False
    assert any(r.startswith("data_dir_symlink") for r in result["reasons"]), result["reasons"]


def test_runtime_dir_symlink_and_identity_symlink_are_rejected(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    data = tmp_path / "data"
    real_rt = tmp_path / "real-runtime"
    real_rt.mkdir()
    (data / "runtime").mkdir(parents=True)
    (data / "runtime" / "runtime_manifest.json").write_text("{}", encoding="utf-8")
    # 身份文件是 symlink → 拒绝（不覆盖他人身份）。
    (data / "runtime" / "runtime_manifest.web.json").symlink_to(
        data / "runtime" / "runtime_manifest.json"
    )
    result = verify_startup_isolation(
        cwd=runtime,
        env={"DATA_DIR": str(data), "LFL_RUNTIME_ROOT": str(runtime)},
        workspace_root=_REPO,
    )
    assert result["ok"] is False
    assert any(r.startswith("identity_target_symlink") for r in result["reasons"]), result["reasons"]
    # 另一负例：runtime 目录本身是 symlink
    data2 = tmp_path / "data2"
    data2.mkdir()
    (data2 / "runtime").symlink_to(real_rt, target_is_directory=True)
    result2 = verify_startup_isolation(
        cwd=runtime,
        env={"DATA_DIR": str(data2), "LFL_RUNTIME_ROOT": str(runtime)},
        workspace_root=_REPO,
    )
    assert result2["ok"] is False
    assert any(r.startswith("runtime_dir_symlink") for r in result2["reasons"]), result2["reasons"]


def test_env_file_outside_runtime_root_is_rejected(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    env_file = other / ".env"
    env_file.write_text("DATA_DIR=/prod\n", encoding="utf-8")
    result = verify_startup_isolation(
        cwd=runtime,
        env={"DATA_DIR": str(tmp_path / "data"), "LFL_RUNTIME_ROOT": str(runtime)},
        workspace_root=_REPO,
        env_file=env_file,
    )
    assert result["ok"] is False
    assert any(r.startswith("env_file_outside_runtime_root") for r in result["reasons"]), result[
        "reasons"
    ]


def test_cwd_not_runtime_root_is_rejected(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    result = verify_startup_isolation(
        cwd=elsewhere,
        env={"DATA_DIR": str(tmp_path / "data"), "LFL_RUNTIME_ROOT": str(runtime)},
        workspace_root=_REPO,
    )
    assert result["ok"] is False
    assert any(r.startswith("cwd_not_runtime_root") for r in result["reasons"]), result["reasons"]


def test_settings_data_dir_mismatch_is_rejected(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    result = verify_startup_isolation(
        cwd=runtime,
        env={"DATA_DIR": str(tmp_path / "data"), "LFL_RUNTIME_ROOT": str(runtime)},
        workspace_root=_REPO,
        settings_data_dir=tmp_path / "other-data",
    )
    assert result["ok"] is False
    assert any(r.startswith("settings_data_dir_mismatch") for r in result["reasons"]), result[
        "reasons"
    ]


def test_identity_not_ok_is_rejected_even_in_shadow_mode(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setattr(
        llm_loop, "__file__", str(tmp_path / "elsewhere" / "llm_loop" / "__init__.py")
    )
    result = verify_startup_isolation(
        cwd=runtime,
        env={
            "DATA_DIR": str(tmp_path / "data"),
            "LFL_RUNTIME_ROOT": str(runtime),
            "RUNTIME_IDENTITY_MODE": "shadow",
        },
        workspace_root=_REPO,
    )
    assert result["ok"] is False
    assert "identity_not_ok" in result["reasons"], result["reasons"]


def test_unreadable_facts_are_rejected(tmp_path, monkeypatch):
    import llm_loop.runtime.identity as identity_mod

    def _boom(*_a, **_kw):
        raise RuntimeError("probe failed")

    monkeypatch.setattr(identity_mod, "compute_identity", _boom)
    result = verify_startup_isolation(cwd=tmp_path, env={}, workspace_root=_REPO)
    assert result["ok"] is False
    assert result["reasons"] == ["isolation_facts_unavailable:RuntimeError"]


def test_enforce_raises_on_denial(tmp_path):
    with pytest.raises(StartupIsolationError) as exc:
        enforce_startup_isolation(
            cwd=tmp_path,
            env={"DATA_DIR": str(tmp_path / "data"), "LFL_RUNTIME_ROOT": str(tmp_path / "rt")},
            workspace_root=_REPO,
        )
    assert exc.value.reasons


# ── 接线：main() 必须在任何写入 / engine 初始化之前核验 ────────────────────────


def test_main_verifies_isolation_before_first_write_and_engine():
    src = (_REPO / "src" / "llm_loop" / "web" / "__init__.py").read_text(encoding="utf-8")
    guard = src.index("verify_startup_isolation(cwd=Path.cwd(), env_file=_env_file)")
    for later in (
        'record_process_start("web")',
        '_checked("web")',
        "engine = build_engine(settings) if workspace_root is None",
        "QueueServerFallback(engine, _hq)",
    ):
        assert src.index(later) > guard, later
    # V12-B8：绑定/授权与 config 检查同样必须先于**首个持久写**（manifest 授权写）。
    first_write = src.index('_checked("web")')
    for check in (
        "validate_binding(host)",
        "settings = load_settings()",
    ):
        assert src.index(check) < first_write, check
    # manifest 授权写是首个持久写；proc_versions 必须在其后（拒绝路径零持久副作用）。
    assert src.index('record_process_start("web")') > first_write
