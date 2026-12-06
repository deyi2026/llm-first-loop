"""Web 启动隔离闸（V12-B6）：任何写入 / engine 初始化之前的只读一致性核验。

背景：C3 已把 **runtime manifest 写入** 授权化（``runtime/manifest.py`` /
``runtime/launch.py``），但 Web 服务入口（``llm_loop.web.main``）仍会在
``record_process_start`` / ``write_runtime_manifest`` / ``build_engine`` 阶段直接写
``data_dir``（含 audit 写探测、knowledge baseline、队列账本、会话与事件流）。当隔离
实例从 linked worktree 启动且未显式给 ``DATA_DIR`` 时，``resolve_runtime_paths`` 会把
data_dir **静默重绑**到主工作树（``data_dir_auto_rebind=True``）——即隔离实例写生产数据。

本模块只做**只读**核验，失败即调用方必须拒绝启动（零副作用）：

- source：加载的 ``llm_loop`` 必须属于 workspace/src（既有 identity 事实，shadow 模式
  也拒绝——shadow 只是诊断，不构成写授权）；
- runtime：启动目录必须等于 runtime root（显式 ``LFL_RUNTIME_ROOT`` 的受管双根合法）；
- config：实际加载的 env 文件必须属于 runtime root（或用户级 ``~/.llm_loop/.env``）；
- data：``data_dir`` 不得被静默重绑到别的根；跨根指向生产数据必须由受管部署记录绑定
  （复用 C3 的 ``managed_service_deployment.json`` 语义）；``data_dir`` 与
  ``<data_dir>/runtime`` 及身份文件不得是 symlink；解析后不得逃逸到生产根；
- 未知一律拒绝（任何事实不可读/异常 → 不启动）。

不新增平台、不改生产 manifest、不重启任何服务；纯函数可注入 env/路径供临时目录正负例。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

DENY_TAG = "STARTUP_ISOLATION_DENIED"

# 用户级配置（不绑定任何工作区）——允许跨根读取，不算混用。
_USER_LEVEL_CONFIG = Path.home() / ".llm_loop" / ".env"


def _resolved(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — 缺失/损坏/不可读即无该事实
        return None
    return raw if isinstance(raw, dict) else None


def _managed_deployment(data_dir: Path) -> dict[str, str] | None:
    """既有受管部署权威（service_control publish 落盘）；无则 None（与 C3 同源语义）。"""

    raw = _read_json(data_dir / "runtime" / "managed_service_deployment.json")
    if raw is None:
        return None
    code_root = str(raw.get("code_root") or "").strip()
    runtime_root = str(raw.get("runtime_root") or "").strip()
    if not code_root and not runtime_root:
        return None
    return {"code_root": code_root, "runtime_root": runtime_root}


def _same_path(left: Any, right: Any) -> bool:
    a, b = str(left or "").strip(), str(right or "").strip()
    if not a or not b:
        return False
    try:
        return _resolved(a) == _resolved(b)
    except Exception:  # noqa: BLE001
        return False


def verify_startup_isolation(
    *,
    cwd: str | Path,
    env: Mapping[str, str] | None = None,
    workspace_root: str | Path | None = None,
    env_file: str | Path | None = None,
    settings_data_dir: str | Path | None = None,
) -> dict[str, Any]:
    """返回 ``{"ok": bool, "reasons": [...], "facts": {...}}``；``ok=False`` 即拒绝启动。

    纯只读：不写任何文件、不启动任何服务。所有事实来自既有 identity / paths 解析。
    """

    from llm_loop.runtime.resolver import legacy_env_snapshot

    values: Mapping[str, str] = legacy_env_snapshot(base_env=env)
    reasons: list[str] = []
    facts: dict[str, Any] = {}
    try:
        from llm_loop.runtime.identity import compute_identity
        from llm_loop.runtime.paths import resolve_runtime_paths

        report = compute_identity(env=values, workspace_root=workspace_root)
        code_root = _resolved(report.workspace_root)
        runtime_root = _resolved(str(report.detail.get("runtime_root") or report.workspace_root))
        expected_cwd = _resolved(cwd)
        data_dir_raw = str(values.get("DATA_DIR", "") or "").strip()
        paths = resolve_runtime_paths(
            data_dir=data_dir_raw or None,
            code_root=code_root,
            env=values,
            data_dir_explicit=bool(data_dir_raw),
        )
        data_dir = _resolved(paths.data_dir)
        common_root = _resolved(paths.git_common_root) if paths.git_common_root else None
        facts.update(
            {
                "identity_ok": bool(report.ok),
                "identity_mode": str(report.mode),
                "workspace_root": str(code_root),
                "runtime_root": str(runtime_root),
                "cwd": str(expected_cwd),
                "llm_loop_module": str(report.llm_loop_module),
                "data_dir": str(data_dir),
                "data_dir_source": str(paths.data_dir_source),
                "data_dir_auto_rebind": bool(paths.data_dir_auto_rebind),
                "git_common_root": str(common_root) if common_root else "",
                "explicit_sidecar_state": bool(paths.explicit_sidecar_state),
            }
        )
    except Exception as exc:  # noqa: BLE001 — 事实不可读即未知 → 拒绝
        return {
            "ok": False,
            "reasons": [f"isolation_facts_unavailable:{type(exc).__name__}"],
            "facts": facts,
        }

    # 1) source：加载代码必须属于 workspace/src（shadow 也拒绝：诊断不构成写授权）。
    if not report.ok:
        reasons.append("identity_not_ok")
    # 2) runtime：启动目录必须等于 runtime root（受管双根由显式 LFL_RUNTIME_ROOT 授权）。
    if runtime_root != expected_cwd:
        reasons.append(f"cwd_not_runtime_root cwd={expected_cwd} runtime_root={runtime_root}")
    # 3) data：静默重绑到别的根 = 隔离实例写生产数据 → 拒绝。
    if paths.data_dir_auto_rebind:
        reasons.append(f"data_dir_auto_rebind data_dir={data_dir}")
    # 4) data 与 config 一致性：settings 解析出的 data_dir 必须与 identity 解析一致。
    if settings_data_dir is not None:
        try:
            settings_resolved = _resolved(settings_data_dir)
        except Exception:  # noqa: BLE001
            settings_resolved = None
        if settings_resolved is None or settings_resolved != data_dir:
            reasons.append(
                f"settings_data_dir_mismatch settings={settings_data_dir} identity={data_dir}"
            )
    # 5) 跨根指向生产数据：仅受管部署记录绑定本进程 code_root/runtime_root 时合法。
    production_root = common_root if common_root and common_root != code_root else None
    if production_root is not None and _within(data_dir, production_root):
        deployment = _managed_deployment(data_dir)
        bound = deployment is not None and (
            _same_path(code_root, deployment["code_root"])
            or _same_path(runtime_root, deployment["runtime_root"])
        )
        if not bound:
            reasons.append(
                "data_dir_inside_production_root_without_managed_binding "
                f"data_dir={data_dir} production_root={production_root}"
            )
    # 6) symlink 混用：data_dir / runtime 目录 / 身份文件不得是 symlink；解析不得逃逸。
    declared_raw = data_dir_raw or str(paths.data_dir)
    try:
        declared = Path(declared_raw).expanduser()
        if declared.is_symlink():
            reasons.append(f"data_dir_symlink path={declared}")
        if data_dir_raw and _resolved(declared_raw) != data_dir:
            reasons.append(f"data_dir_resolution_mismatch declared={declared_raw} resolved={data_dir}")
    except OSError as exc:
        reasons.append(f"data_dir_unresolvable err={type(exc).__name__}")
    rt_dir = data_dir / "runtime"
    try:
        if rt_dir.is_symlink():
            reasons.append(f"runtime_dir_symlink path={rt_dir}")
        for name in ("runtime_manifest.json", "runtime_manifest.web.json"):
            target = rt_dir / name
            if target.is_symlink():
                reasons.append(f"identity_target_symlink path={name}")
    except OSError as exc:
        reasons.append(f"runtime_dir_unresolvable err={type(exc).__name__}")
    # 7) config：实际加载的 env 文件必须属于 runtime root（或用户级配置）。
    if env_file is not None:
        try:
            env_resolved = _resolved(env_file)
        except Exception:  # noqa: BLE001
            env_resolved = None
        if env_resolved is None:
            reasons.append("env_file_unresolvable")
        elif env_resolved != _USER_LEVEL_CONFIG and not _within(env_resolved, runtime_root):
            reasons.append(f"env_file_outside_runtime_root env_file={env_resolved}")
        facts["env_file"] = str(env_resolved)
    facts["production_root"] = str(production_root) if production_root else ""
    return {"ok": not reasons, "reasons": reasons, "facts": facts}


def enforce_startup_isolation(**kwargs: Any) -> dict[str, Any]:
    """核验不通过即抛 ``StartupIsolationError``（调用方不得继续写盘/初始化 engine）。"""

    result = verify_startup_isolation(**kwargs)
    if not result["ok"]:
        raise StartupIsolationError(result)
    return result


class StartupIsolationError(RuntimeError):
    """启动隔离核验未通过：零副作用拒绝（不写 manifest、不建 engine、不启动服务）。"""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.reasons = list(result.get("reasons") or [])
        super().__init__(f"{DENY_TAG} reasons={'; '.join(self.reasons)}")
