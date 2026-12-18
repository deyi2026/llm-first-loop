"""Runtime Manifest（RUNTIME-SOT-WIRE R3，design §2.5 P0.5/P0.6）。

每服务启动产生 <data_dir>/runtime/runtime_manifest.json——运行时身份与
配置的唯一可核验指纹：

  - workspace/git/venv/module/pid（身份事实，来自 R1 IdentityReport）
  - effective config 摘要与 config_hash（来自 R2 EffectiveConfig，已脱敏）
  - providers tracked base / Web local snapshot / env owner / legacy diagnostic / effective hashes
    （漂移治理：区分公开 seed、本机配置与历史 override）

绝不记录 API key：manifest 是落盘文件，密钥脱敏在 resolver.to_summary
源头完成（_mask_secret），本模块不再二次防御性过滤但保持结构不含密钥键。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llm_loop.timekeeping import system_local_now

from .build_identity import compute_build_identity
from .identity import IdentityReport
from .resolver import EffectiveConfig

logger = logging.getLogger(__name__)

_SEMANTIC_SCOPE_KEYS = {
    "memory": "SEMANTIC_MEMORY_ENABLED",
    "archive": "SEMANTIC_ARCHIVE_ENABLED",
    "method": "SEMANTIC_METHOD_ENABLED",
    "docs": "SEMANTIC_DOCS_ENABLED",
    "experience": "SEMANTIC_EXPERIENCE_ENABLED",
}


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def config_hash(ec: EffectiveConfig) -> str:
    """effective 配置指纹（脱敏 values + sources 排序序列化）。

    config reload / override 变化 → hash 必变（R3 验收判据）。
    """
    payload = json.dumps(ec.to_summary(), ensure_ascii=False, sort_keys=True)
    return _sha256_text(payload)


def _manifest_model_providers_raw(ec: EffectiveConfig) -> str:
    """Observe the MODEL_PROVIDERS value the service will actually consume.

    External process environment owns the value.  Before ``runtime.launch`` has
    applied/loaded dotenv, mirror ``load_env_file`` by reading the same env file so
    the launch manifest and the later service manifest describe one source contract.
    """
    raw = str(os.environ.get("MODEL_PROVIDERS", "") or "").strip()
    if raw:
        return raw
    try:
        from .resolver import parse_env_file

        return str(parse_env_file(ec.env_file).get("MODEL_PROVIDERS", "") or "").strip()
    except Exception:
        return ""


def _parse_provider_object(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def providers_hashes(
    data_dir: str | Path, *, model_providers_raw: str | None = None
) -> dict[str, str]:
    """Hash each provider source and identify only the source Registry consumes.

    Runtime priority is ``MODEL_PROVIDERS > providers.local.json > providers.json > L0``.
    ``providers.override.json`` is retained only as historical drift evidence: no
    production Registry consumer reads it, so it must never be labelled effective.
    A malformed higher-priority source yields an unknown/empty effective hash rather
    than falsely attributing a lower-priority file.
    """
    data = Path(data_dir)
    base_p = data / "providers.json"
    local_p = data / "providers.local.json"
    over_p = data / "providers.override.json"
    base_hash = _sha256_file(base_p)
    local_hash = _sha256_file(local_p)
    override_hash = _sha256_file(over_p)
    env_raw = (
        str(os.environ.get("MODEL_PROVIDERS", "") or "").strip()
        if model_providers_raw is None
        else str(model_providers_raw or "").strip()
    )
    env_hash = _sha256_text(env_raw) if env_raw else ""

    if env_raw:
        effective_hash = env_hash if _parse_provider_object(env_raw) is not None else ""
    elif local_p.is_file():
        try:
            local_value = json.loads(local_p.read_text(encoding="utf-8"))
            effective_hash = local_hash if isinstance(local_value, dict) else ""
        except (OSError, json.JSONDecodeError):
            effective_hash = ""
    elif base_p.is_file():
        try:
            base_value = json.loads(base_p.read_text(encoding="utf-8"))
            effective_hash = base_hash if isinstance(base_value, dict) else ""
        except (OSError, json.JSONDecodeError):
            effective_hash = ""
    else:
        effective_hash = ""  # L0 is synthesized runtime state, not a provider-file hash.

    return {
        "providers_base_hash": base_hash,
        "providers_local_hash": local_hash,
        "providers_override_hash": override_hash,
        "providers_env_hash": env_hash,
        "providers_effective_hash": effective_hash,
    }


def _provider_info(
    model_ref: str, data_dir: str | Path, *, model_providers_raw: str = ""
) -> dict[str, Any]:
    """Read provider/model facts from the same effective source as ProviderRegistry."""
    info: dict[str, Any] = {
        "provider_id": "", "provider_endpoint_host": "",
        "provider_meta": {}, "model_meta": {},
    }
    pid, _, mname = model_ref.partition("/")
    info["provider_id"] = pid
    try:
        raw = str(model_providers_raw or "").strip()
        if raw:
            data = _parse_provider_object(raw)
            if data is None:
                return info
        else:
            root = Path(data_dir)
            provider_file = root / "providers.local.json"
            if not provider_file.is_file():
                provider_file = root / "providers.json"
            data = json.loads(provider_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return info
        prov = data.get(pid) or {}
        if not isinstance(prov, dict):
            return info
        info["provider_endpoint_host"] = (
            (prov.get("base_url") or "").split("//")[-1].split("/")[0])
        info["provider_meta"] = prov
        models = prov.get("models") or {}
        info["model_meta"] = (models.get(mname or model_ref, {}) if isinstance(models, dict) else {})
    except Exception:
        # 来源缺失/格式损坏时保持事实为空，绝不伪造更低的（更宽松的）来源
        pass  # source missing/malformed: leave facts empty rather than invent a lower source.
    return info



def _knowledge_runtime_paths(ec: EffectiveConfig, report: IdentityReport):
    """Resolve knowledge paths with the same dotenv-before-service semantics as runtime config."""
    from .paths import resolve_runtime_paths
    from .resolver import parse_env_file

    values = dict(os.environ)
    try:
        dotenv = parse_env_file(ec.env_file)
    except Exception:
        dotenv = {}
    for key in (
        "DATA_DIR",
        "EXPERIENCES_DIR",
        "METHODS_DIR",
        "METHOD_SEED_DIR",
        "SKILLS_DIR",
        "DOCS_DIR",
    ):
        if not str(values.get(key, "") or "").strip():
            raw = str(dotenv.get(key, "") or "").strip()
            if raw:
                values[key] = raw
    data_dir_explicit = bool(str(values.get("DATA_DIR", "") or "").strip())
    return resolve_runtime_paths(
        data_dir=report.data_dir,
        code_root=report.workspace_root,
        env=values,
        data_dir_explicit=data_dir_explicit,
    )


def _guard_code_block() -> dict[str, str]:
    """守卫模块指纹（进程启动时真实加载的那份）；不可得返回 {} 而非编造.

    manifest 由每个服务进程自己在启动时写 → 这里的指纹就是"该服务在跑的
    守卫代码"。service_control status 拿它与源码树比对，回答"改了守卫代码
    要不要重启"。fail-open：helper 不可用/异常返回空 dict，status 侧记为未知。
    """
    try:
        from ..core.guard_code import guard_code_fingerprint

        return guard_code_fingerprint()
    except Exception:  # noqa: BLE001 — 身份事实缺失时留空，不伪造
        return {}


def build_manifest(service: str, ec: EffectiveConfig,
                   report: IdentityReport) -> dict:
    """合并身份事实 + 配置指纹 + providers 各来源/effective hashes。"""
    v = ec.values
    model_ref = v.get("LLM_MODEL", "")
    model_providers_raw = _manifest_model_providers_raw(ec)
    pinfo = _provider_info(
        model_ref, report.data_dir, model_providers_raw=model_providers_raw
    )
    provider_meta = pinfo.get("provider_meta") or {}
    meta = pinfo.get("model_meta") or {}
    max_input_tokens = meta.get("max_input_tokens", provider_meta.get("max_input_tokens", ""))
    max_tokens = meta.get("max_tokens", provider_meta.get("max_tokens", v.get("LLM_MAX_TOKENS", "")))
    build_identity = compute_build_identity(report.workspace_root)
    from .knowledge_health import inspect_knowledge_health

    _knowledge_paths = _knowledge_runtime_paths(ec, report)
    _knowledge_health = inspect_knowledge_health(_knowledge_paths)
    semantic_scopes = {
        name: str(v.get(env_key, "0")).strip().lower() in {"1", "true", "yes", "on"}
        for name, env_key in _SEMANTIC_SCOPE_KEYS.items()
    }
    semantic_scope_sources = {
        name: str(ec.sources.get(env_key, "settings_default"))
        for name, env_key in _SEMANTIC_SCOPE_KEYS.items()
    }
    return {
        # —— 服务与进程 ——
        "service": service,
        "pid": os.getpid(),
        "started_at": system_local_now().isoformat(timespec="seconds"),
        # —— 身份事实（R1 IdentityReport）——
        "workspace_root": report.workspace_root,
        "git_head": report.git_head,
        "python_executable": report.python_executable,
        "venv_root": report.venv_root,
        "llm_loop_module": report.llm_loop_module,
        "identity_ok": report.ok,
        "identity_mode": report.mode,
        "runtime_root": str((report.detail or {}).get("runtime_root")
                            or report.workspace_root),
        # —— release / development build 身份（机械事实，不参与策略）——
        "build_identity": build_identity,
        # —— 守卫层身份（改了守卫代码要重启才生效的对照基准）——
        "guard_code": _guard_code_block(),
        # —— effective 配置（R2，已脱敏）——
        "model_ref": model_ref,
        "provider_id": pinfo["provider_id"],
        "provider_endpoint_host": pinfo["provider_endpoint_host"],
        "history_budget_chars": v.get("HISTORY_MAX_CHARS", ""),
        "max_input_tokens": max_input_tokens,
        "max_tokens": max_tokens,
        "model_context": meta.get("context", ""),
        "data_dir": report.data_dir,
        "config_file": ec.config_file,
        "config_sources": ec.sources,
        "config_hash": config_hash(ec),
        "semantic_scopes": semantic_scopes,
        "semantic_scope_sources": semantic_scope_sources,
        "ignored_shell_env": sorted(ec.ignored_shell_env),
        "knowledge_health": _knowledge_health,
        # —— providers 漂移治理（P0.6）——
        **providers_hashes(report.data_dir, model_providers_raw=model_providers_raw),
    }


_MANIFEST_DENY_TAG = "MANIFEST_WRITE_DENIED"
_IDENTITY_SERVICES = {"web", "feishu", "wecom", "learning"}


def _pid_state(pid: int) -> str:
    """进程状态事实：``dead`` / ``alive_llm_loop`` / ``alive_other`` / ``unknown`` / ``self``.

    ``os.kill(pid, 0)`` 是主探针（不依赖 setuid ``ps``，沙箱内可用）；``ps`` 只用于
    判定进程族。判定不可得一律 ``unknown`` —— 调用方必须 fail-closed，不得把
    "探测失败"当成"旧持有者已死"（2026-12-04 事故放大器）。
    """
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return "dead"
    if pid == os.getpid():
        return "self"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "dead"
    except PermissionError:
        pass  # 进程存在但属其他 uid → 视为存活
    except OSError:
        return "unknown"
    try:
        # -ww：Linux procps 在未显式给 -w/-ww 时按默认宽度（管道下 80 列）截断
        # command=；守卫依赖的 llm_loop 标记常在 argv 末尾，截断后丢失 → 误判
        # alive_other → 不产生 live_holder_conflict → fail-open 覆盖存活持有者
        # （与 2026-12-04 事故同型）。BSD/macOS ps 不截断，但同样接受 -ww。
        result = subprocess.run(
            ["ps", "-ww", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except Exception:  # noqa: BLE001 — 存活但进程族不可判定 → unknown（fail-closed）
        return "unknown"
    command = (result.stdout or "").strip()
    if not command:
        return "dead"
    return "alive_llm_loop" if "llm_loop" in command else "alive_other"


def _read_json_file(path: Path) -> dict | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — 缺失/损坏/不可读 → 无该事实
        return None
    return raw if isinstance(raw, dict) else None


def _same_path(left: object, right: object) -> bool:
    a, b = str(left or "").strip(), str(right or "").strip()
    if not a or not b:
        return False
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except Exception:  # noqa: BLE001
        return False


def _managed_deployment(rt_dir: Path) -> dict | None:
    """既有受管部署权威（service_control publish 落盘）；无则 None。"""
    raw = _read_json_file(rt_dir / "managed_service_deployment.json")
    if raw is None:
        return None
    code_root = str(raw.get("code_root") or "").strip()
    runtime_root = str(raw.get("runtime_root") or "").strip()
    if not code_root and not runtime_root:
        return None
    return {
        "deployment_id": str(raw.get("deployment_id") or ""),
        "generation": raw.get("generation"),
        "code_root": code_root,
        "runtime_root": runtime_root,
    }


def _identity_targets(rt_dir: Path, service: str) -> list:
    """[(路径, 是否 service-specific)]；merged 文件仅在同服务时构成冲突。"""
    targets = []
    if service:
        targets.append((rt_dir / f"runtime_manifest.{service}.json", True))
    targets.append((rt_dir / "runtime_manifest.json", False))
    return targets


def _path_boundary_problems(base: Path, rt_dir: Path, service: str) -> list:
    """身份文件不得经 symlink 逃逸出 data_dir。"""
    problems: list = []
    try:
        if rt_dir.is_symlink():
            problems.append(f"runtime_dir_symlink path={rt_dir}")
        elif rt_dir.exists():
            resolved_base = base.resolve()
            resolved_rt = rt_dir.resolve()
            if resolved_rt != resolved_base and resolved_base not in resolved_rt.parents:
                problems.append(f"runtime_dir_outside_data_dir path={resolved_rt}")
    except OSError as exc:
        problems.append(f"runtime_dir_unresolvable err={type(exc).__name__}")
    for path, _specific in _identity_targets(rt_dir, service):
        try:
            if path.is_symlink():
                problems.append(f"identity_target_symlink path={path.name}")
        except OSError as exc:
            problems.append(
                f"identity_target_unresolvable path={path.name} err={type(exc).__name__}"
            )
    return problems


def authorize_manifest_write(manifest: dict, data_dir: str | Path) -> list:
    """返回拒写原因列表（空 = 授权通过）。

    授权口径：写入者必须是该 identity root 的合法持有者。
      B) 同服务既有 manifest 的持有者仍存活或不可判定 → 拒写（fail-closed）；
      A) root 内存在受管部署记录时，写入者必须绑定其 code_root 或 runtime_root；
      C) 受管 root、或已被 ``identity_ok=true`` 认领的 root，identity 未通过者拒写
         —— shadow 只是诊断，不构成写授权。
    未认领的 root（无既有 manifest、无受管记录）保持历史行为，不新增门槛。
    """
    reasons: list = []
    base = Path(data_dir)
    rt_dir = base / "runtime"
    service = str(manifest.get("service") or "").strip()
    try:
        new_pid = int(manifest.get("pid") or 0)
    except (TypeError, ValueError):
        new_pid = 0
    identity_ok = manifest.get("identity_ok") is True

    reasons.extend(_path_boundary_problems(base, rt_dir, service))

    claimed_verified = False
    for path, is_specific in _identity_targets(rt_dir, service):
        old = _read_json_file(path)
        if old is None:
            continue
        old_service = str(old.get("service") or "").strip()
        if not is_specific and service and old_service and old_service != service:
            continue  # merged 文件的跨服务 last-writer 语义保留
        if old.get("identity_ok") is True:
            claimed_verified = True
        old_pid = old.get("pid")
        if (not isinstance(old_pid, int) or isinstance(old_pid, bool)
                or old_pid <= 0 or old_pid == new_pid):
            continue
        state = _pid_state(old_pid)
        if state in ("alive_llm_loop", "unknown"):
            reasons.append(
                f"live_holder_conflict file={path.name} pid={old_pid} state={state}"
            )

    deployment = _managed_deployment(rt_dir)
    if deployment is not None:
        if not identity_ok:
            reasons.append("identity_not_ok_in_managed_root")
        bound = (
            _same_path(manifest.get("workspace_root"), deployment["code_root"])
            or _same_path(manifest.get("runtime_root"), deployment["runtime_root"])
        )
        if not bound:
            reasons.append(
                "managed_binding_mismatch "
                f"workspace_root={manifest.get('workspace_root')!r} "
                f"runtime_root={manifest.get('runtime_root')!r} "
                f"code_root={deployment['code_root']!r} "
                f"deployment_runtime_root={deployment['runtime_root']!r}"
            )
    elif claimed_verified and not identity_ok:
        reasons.append("identity_not_ok_over_verified_claim")
    return reasons


def _existing_live_service_manifest(
    rt_dir: Path, service: str, new_pid: int
) -> bool:
    """兼容旧调用点：同服务 specific 身份是否由存活/不可判定进程持有。

    语义较 2026-09-24 版收紧：探测不可得不再 fail-open 放行，而是按"仍被持有"
    处理（fail-closed）。真正的拒写判定统一走 authorize_manifest_write。
    """
    specific = rt_dir / f"runtime_manifest.{service}.json"
    old = _read_json_file(specific)
    if old is None:
        return False
    old_pid = old.get("pid")
    if (not isinstance(old_pid, int) or isinstance(old_pid, bool)
            or old_pid <= 0 or old_pid == new_pid):
        return False
    return _pid_state(old_pid) in ("alive_llm_loop", "unknown")


def _tmp_for(target: Path) -> Path:
    """按写入方 pid + 线程命名 tmp：并发写方互不踩踏，rename 原子性不变。"""
    return target.with_name(
        f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )


def _report_deny(manifest: dict, base: Path, reasons: list) -> None:
    detail = "; ".join(reasons)
    logger.error(
        "%s data_dir=%s service=%s pid=%s reasons=%s",
        _MANIFEST_DENY_TAG, base, manifest.get("service"),
        manifest.get("pid"), detail,
    )
    print(
        f"[runtime-manifest][{_MANIFEST_DENY_TAG}] data_dir={base} "
        f"service={manifest.get('service')} pid={manifest.get('pid')} "
        f"reasons={detail}",
        file=sys.stderr,
    )


def write_manifest_checked(
    manifest: dict, data_dir: str | Path
) -> tuple[Path | None, list]:
    """授权 + 原子落盘；返回 ``(落盘路径或 None, 拒写原因列表)``。

    调用方必须区分两类事实（V12-C4）：
      - ``reasons`` 非空 ⇒ **授权拒绝**：调用方不得继续（launch 必须非零退出、
        不得初始化 service）；
      - ``reasons`` 为空且路径为 None ⇒ 未落盘但无授权问题（观测事实缺失）；
      - 落盘 I/O 故障以异常抛出（``OSError``），由调用方决定 fail-open。
    """
    base = Path(data_dir)
    rt_dir = base / "runtime"
    try:
        reasons = authorize_manifest_write(manifest, data_dir)
    except Exception as exc:  # noqa: BLE001 — 授权不可判定必须 fail-closed 为「拒绝」
        # 授权判定本身抛错 ≠ 落盘 I/O 故障：未知身份/存活持有者绝不能被调用方
        # 当成普通观测故障而 fail-open 继续（V12-C6）。以原因码返回，调用方按拒绝处置。
        reasons = [f"authorization_unavailable err={type(exc).__name__}"]
    if reasons:
        _report_deny(manifest, base, reasons)
        return None, reasons
    rt_dir.mkdir(parents=True, exist_ok=True)
    out = rt_dir / "runtime_manifest.json"
    tmp = _tmp_for(out)
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(out)
    # P0-A shared-service ownership: preserve a service-specific live identity in
    # addition to the historical last-writer compatibility manifest. PID is an
    # observation only; it never grants lifecycle authority.
    service = str(manifest.get("service") or "").strip()
    if service in _IDENTITY_SERVICES:
        specific = rt_dir / f"runtime_manifest.{service}.json"
        specific_tmp = _tmp_for(specific)
        specific_tmp.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        specific_tmp.replace(specific)
    return out, []


def write_manifest(manifest: dict, data_dir: str | Path) -> Path | None:
    """原子写 <data_dir>/runtime/runtime_manifest.json（tmp + rename）。

    未获授权（见 authorize_manifest_write）时**不写任何文件**并返回 None：
    明确只读，绝不覆盖生产/他人身份；诊断打到 stderr 与 logger。

    需要区分"授权拒绝"与"落盘失败"的调用方（V12-C4：launch 启动门禁）请用
    :func:`write_manifest_checked`。
    """
    out, _reasons = write_manifest_checked(manifest, data_dir)
    return out


def _resolved_root(value: object) -> Path | None:
    """env/manifest 声明的根 → 实际解析根（相对值按当前 cwd 锚定）；不可判定返回 None。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        return path.resolve()
    except Exception:  # noqa: BLE001 — 不可判定即未知，调用方 fail-closed
        return None


def engine_target_data_dir(env: Mapping[str, str] | None = None) -> Path | None:
    """服务引擎**实际**将写入的数据根（Settings 视图）。

    与 ``llm_loop.config.load_settings`` 同口径：``code_root`` 取**实际加载的包根**
    （``config._CODE_ROOT``），而不是 ``LFL_WORKSPACE_ROOT``/cwd——后者只是身份视图。
    二者不同源时，manifest 声明的根与 engine 实际写入的根可能不同，这正是必须核对的
    "实际 target"。解析失败返回 None（调用方必须 fail-closed）。
    """
    from .resolver import legacy_env_snapshot

    values = legacy_env_snapshot(base_env=env)
    try:
        from llm_loop.config import _CODE_ROOT

        from .paths import resolve_runtime_paths

        raw = str(values.get("DATA_DIR", "") or "").strip()
        return resolve_runtime_paths(
            data_dir=raw or None,
            code_root=_CODE_ROOT,
            env=values,
            data_dir_explicit=bool(raw),
        ).data_dir
    except Exception:  # noqa: BLE001 — 不可判定即未知
        return None


def engine_target_reasons(manifest: dict, env: Mapping[str, str] | None = None) -> list:
    """manifest 声明的 data_dir 与引擎实际 target 不一致 → 拒启动/拒写原因列表。

    空列表 = 一致（或 manifest 未声明 data_dir，无一致性主张可核——真实
    ``build_manifest`` 必带该字段）。非空即"实际 target 与声明不一致或不可判定"，
    调用方必须拒绝启动（fail-closed）。
    """
    declared = _resolved_root(manifest.get("data_dir"))
    if declared is None:
        return []
    actual = engine_target_data_dir(env)
    if actual is None:
        return [f"engine_target_unknown view=settings declared={declared}"]
    if actual != declared:
        return [
            f"engine_target_mismatch view=settings declared={declared} actual={actual}"
        ]
    return []


def engine_data_root_warnings(manifest: dict, env: Mapping[str, str] | None = None) -> list:
    """``LFL_DATA_DIR`` 写方视图与声明根不一致 → 诊断（**不阻断**）。

    audit / scheduler / interop 等写方直接读 ``LFL_DATA_DIR``（缺省回落相对 ``data``
    或包根 ``data``），与 Settings 视图是两条独立权威；不一致时 manifest 声明的根
    不能代表全部落盘面。这里只发诊断：硬门由隔离启动预检（scripts/v12c4_isolation_precheck.py）
    负责，避免对既有合法启动形态（ambient LFL_DATA_DIR 与 toml DATA_DIR 不同）误拦。
    """
    declared = _resolved_root(manifest.get("data_dir"))
    if declared is None:
        return []
    from .resolver import legacy_env_snapshot

    values = legacy_env_snapshot(base_env=env)
    raw = str(values.get("LFL_DATA_DIR", "") or "").strip()
    if not raw:
        return [
            "lfl_data_dir_view=unset fallback=cwd-relative-or-package-data "
            f"declared={declared}"
        ]
    actual = _resolved_root(raw)
    if actual is None:
        return [f"lfl_data_dir_view=unresolvable raw={raw!r} declared={declared}"]
    if actual != declared:
        return [
            f"lfl_data_dir_view=mismatch declared={declared} actual={actual}"
        ]
    return []


# ---- V12-C6 F3：实际写方根一致性（隔离实例硬门 / 受管绑定实例只诊断） ----
#
# 2026-12-04 C5 探针实证：DATA_DIR=<候选根> + LFL_DATA_DIR=<生产根> 时，两道既有闸
# （authorize_manifest_write 与 engine_target_reasons）全 PASS，而 content_digest 等
# 第二写方仍按 LFL_DATA_DIR 写进生产 data。以下视图逐条对应**代码里真实存在的解析
# 表达式**（非推测）；新增写方必须在此登记，否则隔离实例会出现未覆盖的落盘面。


def _pkg_root_data() -> Path | None:
    """``web/routes.py`` 的 ``Path(__file__).resolve().parents[3] / "data"``。

    routes.py 位于 ``<pkg>/llm_loop/web/routes.py``，parents[3] 等价于
    ``<pkg>/llm_loop/__init__.py`` 的 parents[2]（源码布局=工作区根；wheel=venv/lib/pythonX.Y）。
    """
    try:
        import llm_loop

        return Path(llm_loop.__file__).resolve().parents[2] / "data"
    except Exception:  # noqa: BLE001 — 不可判定即未知，调用方 fail-closed
        return None


def _scheduler_root(values: Mapping[str, str]) -> Path | None:
    """``core/scheduler.py`` 的 ``business_config_snapshot("scheduler").get("LFL_DATA_DIR","data")``。

    注意这是**已解析配置**视图（runtime.toml > legacy .env > env），与直接读
    ``os.environ`` 的写方可能不同源——两者都必须核。
    """
    try:
        from .resolver import business_config_snapshot

        raw = str(
            business_config_snapshot("scheduler", env=values).get("LFL_DATA_DIR", "data")
            or "data"
        ).strip()
        return _resolved_root(raw or "data")
    except Exception:  # noqa: BLE001 — 不可判定即未知
        return None


_SCHEDULER_MODULE = "llm_loop.core.scheduler"


def _scheduler_materialized_roots() -> list:
    """已加载 ``core/scheduler`` 时**实际冻结**的写方根（只读 ``sys.modules``，不导入）。

    ``core/scheduler.py`` 在 import 时冻结 ``_SCHEDULE_PATH``（:33），并把它绑定为
    ``ScheduleStore.__init__`` 的默认参数（:387，即无参 ``ScheduleStore()`` 的实际落盘面，
    见 ``tools/builtin/schedule.py:185/547/699``）；``_notify_via_interop`` 的 data_root
    回退同样取 ``_SCHEDULE_PATH.parent``（:1520）。模块一旦加载，这些落盘面由**导入时**
    事实决定，可能与按当前 env 重新解析的 ``scheduler_snapshot`` 视图分裂——两处都必须核。

    返回 ``[(view, root_or_None, source)]``；模块未加载返回空列表（按真实解析契约由
    ``scheduler_snapshot`` 覆盖，不为探测引入有副作用的 import）。模块已加载但事实不可读
    ⇒ root=None，调用方 fail-closed。
    """
    module = sys.modules.get(_SCHEDULER_MODULE)
    if module is None:
        return []
    missing = object()
    attr = getattr(module, "_SCHEDULE_PATH", missing)
    try:
        defaults = module.ScheduleStore.__init__.__defaults__ or ()
        default = defaults[0] if defaults else missing
    except Exception:  # noqa: BLE001 — 不可判定即未知，调用方 fail-closed
        default = missing

    def _data_root(value: object) -> Path | None:
        """冻结的 ``schedule.json`` 路径 → 其**所在数据根**（与其它视图同口径）。"""
        resolved = _resolved_root(value)
        return None if resolved is None else resolved.parent

    return [
        (
            "scheduler_materialized_store",
            None if default is missing else _data_root(default),
            "core/scheduler.py:387 ScheduleStore 默认参数（import 时冻结）",
        ),
        (
            "scheduler_materialized_attr",
            None if attr is missing else _data_root(attr),
            "core/scheduler.py:33,1520 _SCHEDULE_PATH（import 时冻结）",
        ),
    ]


def _review_report_fallback_root() -> Path | None:
    """``tools/review_report.py`` 在 LFL_DATA_DIR 与 DATA_DIR 均未设时的 ``workspace_base()/data``。"""
    try:
        from llm_loop.core.run_context import workspace_base

        return _resolved_root(str(Path(workspace_base()).absolute() / "data"))
    except Exception:  # noqa: BLE001
        return None


def writer_root_views(env: Mapping[str, str] | None = None) -> list:
    """每个**激活**写方视图的解析根（机械事实，不做判定）。

    返回 ``[{"view","root","source","containment"}]``；``root`` 为 None 表示该视图
    不可判定（调用方必须 fail-closed）。``containment=True`` 表示该视图是文件级
    覆盖路径，判定用「必须落在授权根内」而非「必须等于授权根」。

    未登记的已知写方（避免误拦）：``core/history.py`` 的
    ``_persist_semantic_state`` / ``_decision_line_frame`` 在 src 内**无调用方**
    （仅定义），当前不构成活动落盘面；``core/interop_watch.py`` 与
    ``engine_services/interop.py`` 的 inbox 基准来自 ``settings.data_dir``
    （factory.py:2910 / coordinator_light.py:812），已由 ``settings`` 视图覆盖。
    """
    from .resolver import legacy_env_snapshot

    values = legacy_env_snapshot(base_env=env)
    views: list = []

    def _add(view: str, root: Path | None, source: str, *, containment: bool = False) -> None:
        views.append({
            "view": view,
            "root": None if root is None else str(root),
            "source": source,
            "containment": containment,
        })

    _add("settings", engine_target_data_dir(values),
         "llm_loop/config.py:load_settings(_CODE_ROOT)+runtime/paths.py")
    raw_lfl = str(values.get("LFL_DATA_DIR", "") or "").strip()
    if raw_lfl:
        _add("lfl_data_dir_env", _resolved_root(raw_lfl),
             "web/routes.py:3028,3067,3178,3225,3408,3455,3851,4092;"
             "llm/client.py:967;resources/content_digest.py:117;tools/review_report.py:124")
    else:
        _add("lfl_fallback_cwd_data", _resolved_root("data"),
             "llm/client.py:967;web/routes.py:4092;resources/content_digest.py:117")
        _add("lfl_fallback_pkg_root_data", _pkg_root_data(),
             "web/routes.py:3028,3067,3178,3225,3408,3455,3851")
    raw_data = str(values.get("DATA_DIR", "") or "").strip()
    _add("data_dir_env", _resolved_root(raw_data or "./data"),
         "introspection/proc_version.py:139")
    raw_trace = str(values.get("LLM_PAYLOAD_TRACE_PATH", "") or "").strip()
    if raw_trace:
        trace = _resolved_root(raw_trace)
        _add("payload_trace_override", None if trace is None else trace.parent,
             "llm/client.py:964", containment=True)
    raw_key = str(values.get("LFL_CONTENT_HMAC_KEY_FILE", "") or "").strip()
    if raw_key:
        key = _resolved_root(raw_key)
        _add("content_hmac_key_override", None if key is None else key.parent,
             "resources/content_digest.py:122", containment=True)
    _add("scheduler_snapshot", _scheduler_root(values), "core/scheduler.py:33")
    # V12-C7：模块已加载时，导入时冻结的实际落盘面与上面的重解析视图可能分裂——
    # 两者都登记（未加载则为空，不为探测引入有副作用的 import）。
    for _view, _root, _source in _scheduler_materialized_roots():
        _add(_view, _root, _source)
    if not raw_lfl and not raw_data:
        _add("review_report_fallback", _review_report_fallback_root(),
             "tools/review_report.py:122-128")
    return views


def _writer_root_problems(data_dir: str | Path, env: Mapping[str, str] | None = None) -> list:
    """[(kind, view, root, authorized, source, containment)]；kind ∈ {mismatch, unknown}。"""
    authorized = _resolved_root(data_dir)
    problems: list = []
    if authorized is None:
        return [("unknown", "authorized_root", None, None, "caller", False)]
    for view in writer_root_views(env):
        name = view["view"]
        source = view["source"]
        containment = bool(view["containment"])
        raw = view["root"]
        if raw is None:
            problems.append(("unknown", name, None, authorized, source, containment))
            continue
        root = _resolved_root(raw)
        if root is None:
            problems.append(("unknown", name, None, authorized, source, containment))
            continue
        if containment:
            if root != authorized and authorized not in root.parents:
                problems.append(("mismatch", name, root, authorized, source, containment))
        elif root != authorized:
            problems.append(("mismatch", name, root, authorized, source, containment))
    return problems


def writer_root_reasons(
    manifest: dict, data_dir: str | Path, *, env: Mapping[str, str] | None = None
) -> list:
    """F3 **严格**判定：所有激活写方根必须等于授权根（文件级覆盖须落在授权根内）。

    非空即「写方分裂或不可判定」——隔离实例必须拒启动（fail-closed）。
    本函数不含受管豁免；需要按实例身份区分的调用方请用 :func:`writer_root_gate`。
    """
    del manifest  # 判定只依赖授权根与实际写方视图；manifest 由调用方用于诊断输出
    return [
        f"writer_root_{kind} view={view} "
        f"root={root if root is not None else 'unresolvable'} "
        f"authorized={authorized} source={source}"
        for kind, view, root, authorized, source, _c in _writer_root_problems(data_dir, env)
    ]


def _managed_bound(manifest: dict, data_dir: str | Path) -> bool:
    """本实例是否就是受管部署本身（root 内有受管记录且身份绑定命中）。"""
    deployment = _managed_deployment(Path(data_dir) / "runtime")
    if deployment is None:
        return False
    return (
        _same_path(manifest.get("workspace_root"), deployment["code_root"])
        or _same_path(manifest.get("runtime_root"), deployment["runtime_root"])
    )


def writer_root_gate(
    manifest: dict, data_dir: str | Path, *, env: Mapping[str, str] | None = None
) -> tuple[list, list]:
    """F3 裁决实现：返回 ``(拒启动原因, 诊断)``。

    - **受管绑定实例**（合法受管双根 / 历史配置）：原因恒空，分裂与未知只进诊断，
      并附明确迁移理由——不静默重绑、不无依据误拦生产/升级入口；
    - **其它实例（真实隔离实例）**：任何写方根与授权根不一致、或任一视图不可判定
      （未知）→ 原因非空，调用方必须非零退出、不得初始化服务。
    """
    problems = _writer_root_problems(data_dir, env)
    if not problems:
        return [], []
    if _managed_bound(manifest, data_dir):
        return [], [
            f"writer_root_split view={view} "
            f"root={root if root is not None else 'unresolvable'} "
            f"authorized={authorized} source={source} "
            f"action=explicit_migration_required no_silent_rebind"
            for _kind, view, root, authorized, source, _c in problems
        ]
    return [
        f"writer_root_{kind} view={view} "
        f"root={root if root is not None else 'unresolvable'} "
        f"authorized={authorized} source={source}"
        for kind, view, root, authorized, source, _c in problems
    ], []


def read_manifest(data_dir: str | Path) -> dict | None:
    """读 manifest（缺失/损坏返回 None，fail-open 不抛）。"""
    p = Path(data_dir) / "runtime" / "runtime_manifest.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def default_data_dir() -> str:
    """与 identity.compute_identity 同口径（DATA_DIR env → workspace/data）。"""
    import llm_loop as _lfl
    ws = Path(_lfl.__file__).resolve().parents[2]  # __init__.py → llm_loop → src → workspace
    from .paths import resolve_runtime_paths

    raw = str(os.environ.get("DATA_DIR", "") or "").strip()
    return str(
        resolve_runtime_paths(
            data_dir=raw or None,
            code_root=ws,
            env=os.environ,
            data_dir_explicit=bool(raw),
        ).data_dir
    )


def health_identity(data_dir: str | Path | None = None) -> dict:
    """/health 精简 identity（design P0.5：查问题先看 health，不猜 .env）。

    必须暴露 identity_ok/identity_mode/pid/started_at：第一次只读探测就要能看见
    "这份 manifest 不是合法身份写的"（2026-12-04 事故：/health 表面正常，而 manifest
    已被 identity_ok=false 的隔离实例覆盖）。
    """
    m = read_manifest(data_dir or default_data_dir()) or {}
    return {
        "workspace": m.get("workspace_root", ""),
        "git_head": m.get("git_head", ""),
        "service": m.get("service", ""),
        "model": m.get("model_ref", ""),
        "provider": m.get("provider_id", ""),
        "config_hash": m.get("config_hash", ""),
        "build_identity": m.get("build_identity", {}),
        "knowledge": m.get("knowledge_health", {}),
        "pid": m.get("pid"),
        "started_at": m.get("started_at", ""),
        "identity_ok": m.get("identity_ok"),
        "identity_mode": m.get("identity_mode", ""),
        "runtime_root": m.get("runtime_root", ""),
    }


def write_runtime_manifest(service: str, data_dir: str | Path | None = None) -> Path | None:
    """R3 便捷落盘: 身份事实 + 配置指纹 + providers source/effective hashes → runtime_manifest.json.

    （2026-08-30 重写——恢复半改工作区丢失的未提交 API；原"无参 write_manifest()"
    的等价物，显式 service 参数更清晰。）

    授权前置：未获授权时**不做任何生产数据副作用**（audit 写探测 / knowledge
    baseline / recovery receipt 一律不执行），只发诊断并返回 None——即"明确只读"。
    其余异常仍 fail-open 返回 None（服务启动路径不因落盘失败阻断）。返回落盘 Path。

    兼容缝（V12-C6）：本函数保留历史语义——授权拒绝与观测故障**都**只表现为
    ``None``，调用方无法区分。需要「授权/目标拒绝必须非零拒启动」与「普通观测 I/O
    故障可 fail-open 继续」两类事实分离的调用方请用
    :func:`write_runtime_manifest_checked`（返回 :class:`RuntimeManifestOutcome`）。
    """
    try:
        from llm_loop.runtime.identity import compute_identity
        from llm_loop.runtime.resolver import resolve_effective

        report = compute_identity()
        ec = resolve_effective(service)
        manifest = build_manifest(service, ec, report)
        target_data_dir = data_dir or report.data_dir
        reasons = authorize_manifest_write(manifest, target_data_dir)
        if reasons:
            detail = "; ".join(reasons)
            logger.error("%s service=%s data_dir=%s reasons=%s",
                         _MANIFEST_DENY_TAG, service, target_data_dir, detail)
            print(f"[runtime-manifest][{_MANIFEST_DENY_TAG}] service={service} "
                  f"data_dir={target_data_dir} reasons={detail}", file=sys.stderr)
            return None
        from .audit_health import probe_audit_write

        manifest["audit_write_health"] = probe_audit_write(Path(target_data_dir) / "audit")
        from .knowledge_health import (
            ensure_knowledge_baseline,
            inspect_knowledge_health,
            write_recovery_receipt,
        )

        paths = _knowledge_runtime_paths(ec, report)
        ensure_knowledge_baseline(paths, manifest.get("knowledge_health", {}))
        manifest["knowledge_health"] = inspect_knowledge_health(paths)
        out = write_manifest(manifest, target_data_dir)
        write_recovery_receipt(
            target_data_dir, paths, manifest.get("knowledge_health", {}), service=service
        )
        return out
    except Exception:  # noqa: BLE001 — R3 语义: fail-open 不阻断启动
        return None


@dataclass(frozen=True)
class RuntimeManifestOutcome:
    """:func:`write_runtime_manifest_checked` 的结构化结果（V12-C6）。

    调用方**必须**按类别处置（两类事实不可混同）：

    - ``reasons`` 非空 ⇒ **授权/目标拒绝**（含写时授权翻转）：调用方必须非零退出、
      不得初始化 service；本函数在此之前**不做任何生产数据副作用**。
    - ``reasons`` 为空且 ``failure`` 非空 ⇒ **普通观测 I/O 故障**（audit 探测 /
      knowledge baseline / 落盘 / recovery receipt）：R3 可观测 fail-open，
      调用方可继续启动，但必须把 ``failure`` 打到诊断面。
    - ``reasons`` 为空且 ``path`` 非空 ⇒ 正常落盘。
    """

    path: Path | None = None
    reasons: tuple[str, ...] = ()
    failure: str | None = None

    def __iter__(self):
        """2 值解包兼容（V12-B8 web 入口契约）：``path, reasons = outcome``。

        B8 入口按 ``write_manifest_checked`` 同口径解包两值，并把
        ``reasons`` 非空判为授权拒绝、``path is None`` 且 reasons 空判为
        「未落盘但无授权问题 → R3 fail-open 继续」。本对象满足该契约；
        ``failure`` 只经属性读取（``outcome.failure``），不参与解包——
        「普通观测 I/O 故障」与「授权拒绝」的完整分离以属性为准。
        """
        yield self.path
        yield self.reasons

    @property
    def denied(self) -> bool:
        """授权/目标拒绝（含写时翻转）——必须拒启动。"""
        return bool(self.reasons)

    @property
    def persisted(self) -> bool:
        return self.path is not None


def write_runtime_manifest_checked(
    service: str,
    data_dir: str | Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> RuntimeManifestOutcome:
    """R3 便捷落盘的**可判定**版本：区分「授权/目标拒绝」与「普通观测 I/O 故障」。

    与 :func:`write_runtime_manifest` 的差异（V12-C6，仅修 C5 已证实缺口）：

    1. 身份/配置事实不可得（``compute_identity`` / ``resolve_effective`` /
       ``build_manifest`` 抛错）⇒ **拒绝**（``manifest_facts_unavailable``）：
       无身份事实即无法判定写入者是否有权，绝不能按普通 I/O 故障 fail-open。
    2. 授权与目标一致性判定（``authorize_manifest_write`` +
       ``engine_target_reasons`` + ``writer_root_gate`` + 声明根/落盘根一致）
       **先于任何生产数据副作用**：拒绝时零 audit 探测、零 knowledge baseline、
       零 manifest 落盘、零 recovery receipt。
    3. 授权落盘（``write_manifest_checked``，含写时复授权）**先于** audit 探测与
       knowledge baseline（V12-C7）：初次授权拒绝与写时翻转拒绝两条路径都是
       **零持久写**（假根实测：翻转后目标根 ``rglob`` 为空）。
    4. 观测事实（``audit_write_health``）回写 manifest 走**第二次授权落盘**；该次回写
       若被拒 ⇒ **拒绝**，且不再写 baseline / recovery receipt。此时残留仅限 audit 写
       探测创建的**空目录**（``<data>/audit``、``<data>/audit/tool_execution``，无任何
       文件内容），且发生在本实例已成功授权落盘之后——如实记录，不宣称零写。
    5. 授权之后的观测/落盘异常 ⇒ ``failure``（fail-open，不拒启动），并尽量保留
       manifest 落盘（身份记录比探测更重要）。

    未知身份、存活/不可判定持有者一律走 ``reasons``（拒绝），不会被归为 ``failure``。
    """
    from llm_loop.runtime.identity import compute_identity
    from llm_loop.runtime.resolver import resolve_effective

    try:
        report = compute_identity()
        ec = resolve_effective(service)
        manifest = build_manifest(service, ec, report)
    except Exception as exc:  # noqa: BLE001 — 身份/配置事实不可得 ⇒ 拒绝（fail-closed）
        reason = f"manifest_facts_unavailable stage=identity_or_config err={type(exc).__name__}"
        logger.error("%s service=%s reasons=%s", _MANIFEST_DENY_TAG, service, reason)
        print(f"[runtime-manifest][{_MANIFEST_DENY_TAG}] service={service} "
              f"reasons={reason}", file=sys.stderr)
        return RuntimeManifestOutcome(None, (reason,), None)

    target_data_dir = data_dir or report.data_dir
    base = Path(target_data_dir)

    reasons: list = []
    diagnostics: list = []
    try:
        reasons.extend(authorize_manifest_write(manifest, target_data_dir))
    except Exception as exc:  # noqa: BLE001 — 授权不可判定 ⇒ 拒绝
        reasons.append(f"authorization_unavailable err={type(exc).__name__}")
    if not reasons:
        try:
            reasons.extend(engine_target_reasons(manifest, env))
            declared = _resolved_root(manifest.get("data_dir"))
            if declared is not None and not _same_path(declared, target_data_dir):
                reasons.append(
                    f"write_root_mismatch declared={declared} target={_resolved_root(target_data_dir)}"
                )
            gate_reasons, gate_diagnostics = writer_root_gate(manifest, target_data_dir, env=env)
            reasons.extend(gate_reasons)
            diagnostics.extend(gate_diagnostics)
        except Exception as exc:  # noqa: BLE001 — 目标一致性不可判定 ⇒ 拒绝
            reasons.append(f"target_check_unavailable err={type(exc).__name__}")

    if reasons:
        _report_deny(manifest, base, reasons)
        return RuntimeManifestOutcome(None, tuple(reasons), None)
    for note in diagnostics:
        logger.warning("MANIFEST_DATA_ROOT_SPLIT service=%s %s", service, note)
        print(f"[runtime-manifest][DATA_ROOT_SPLIT] service={service} {note}",
              file=sys.stderr)

    failures: list = []
    paths = None

    # V12-C7：授权落盘**先于**任何观测/基线副作用——写时复授权（TOCTOU）在此发生，
    # 拒绝时本函数尚未做过任何持久写（零 audit 探测、零 knowledge baseline、零 receipt）。
    try:
        out, write_reasons = write_manifest_checked(manifest, target_data_dir)
    except Exception as exc:  # noqa: BLE001 — 落盘 I/O 故障 ⇒ failure（fail-open）
        out, write_reasons = None, []
        failures.append(f"manifest_write err={type(exc).__name__}")
    if write_reasons:
        # 写时授权翻转（TOCTOU）：必须拒启动，且此前零持久写、零 recovery receipt。
        _report_deny(manifest, base, list(write_reasons))
        return RuntimeManifestOutcome(None, tuple(write_reasons), None)

    # 观测：audit 写探测（授权之后；失败只进 failure，不拒启动）。
    try:
        from .audit_health import probe_audit_write

        manifest["audit_write_health"] = probe_audit_write(base / "audit")
    except Exception as exc:  # noqa: BLE001 — 观测故障，不拒启动
        failures.append(f"audit_probe err={type(exc).__name__}")
        manifest["audit_write_health"] = {
            "ok": False, "stage": "probe_exception", "error": type(exc).__name__,
        }

    # 观测事实回写 manifest：第二次**授权**落盘（仍受写时复授权保护，不静默绕过）。
    # 消费者（service_control / unified_release）只对 ``ok is False`` 反应，缺字段容忍。
    if out is not None:
        try:
            out2, reasons2 = write_manifest_checked(manifest, target_data_dir)
        except Exception as exc:  # noqa: BLE001 — 落盘 I/O 故障 ⇒ failure（fail-open）
            out2, reasons2 = None, []
            failures.append(f"manifest_health_write err={type(exc).__name__}")
        if reasons2:
            # 观测回写时授权翻转：拒启动；基线与 recovery receipt 一律不再写。
            _report_deny(manifest, base, list(reasons2))
            return RuntimeManifestOutcome(None, tuple(reasons2),
                                          "; ".join(failures) or None)
        if out2 is not None:
            out = out2
        else:
            failures.append("manifest_health_not_persisted")
    elif not failures:
        # 无拒绝、无异常却未落盘：按观测故障如实记录，不静默伪装成成功。
        failures.append("manifest_not_persisted")

    # 基线与恢复回执：全部授权判定之后执行，拒绝路径不遗留任何内容写。
    try:
        from .knowledge_health import (
            ensure_knowledge_baseline,
            inspect_knowledge_health,
        )

        paths = _knowledge_runtime_paths(ec, report)
        ensure_knowledge_baseline(paths, manifest.get("knowledge_health", {}))
        manifest["knowledge_health"] = inspect_knowledge_health(paths)
    except Exception as exc:  # noqa: BLE001 — 观测/基线故障，不拒启动
        failures.append(f"knowledge_baseline err={type(exc).__name__}")

    if paths is not None:
        try:
            from .knowledge_health import write_recovery_receipt

            write_recovery_receipt(
                target_data_dir, paths, manifest.get("knowledge_health", {}), service=service
            )
        except Exception as exc:  # noqa: BLE001 — 观测故障，不拒启动
            failures.append(f"recovery_receipt err={type(exc).__name__}")
    return RuntimeManifestOutcome(out, (), "; ".join(failures) or None)
