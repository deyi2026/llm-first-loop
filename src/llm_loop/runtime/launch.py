"""统一服务启动入口（RUNTIME-SOT-WIRE R2）。

用法：
  python -m llm_loop.runtime.launch web   [--model X] [--port N]
  python -m llm_loop.runtime.launch feishu [--model X]
  python -m llm_loop.runtime.launch learning [--model X]
  python -m llm_loop.runtime.launch web --dry-run   # 只打印 effective 配置

shell 脚本（restart_system.sh/restart_mirror.sh）只负责进程管理（stop/PID/nohup/日志）；
业务配置语义全部在此解析（resolver → identity 守卫 → 服务入口）。
"""
from __future__ import annotations

import argparse
import os
import runpy
import sys
from pathlib import Path

from .audit_health import probe_audit_write
from .git_anchor import with_git_anchor
from .identity import check_identity
from .manifest import (
    authorize_manifest_write,
    build_manifest,
    engine_data_root_warnings,
    engine_target_reasons,
    write_manifest,
    write_manifest_checked,
    writer_root_gate,
)
from .resolver import apply_to_environ, legacy_env_snapshot, resolve_effective

# 退出码（V12-C4）：拒绝必须发生在任何 service 初始化之前，且必须非零。
EXIT_AUTH_DENIED = 77  # EX_NOPERM：身份/隔离授权拒绝，不得启动服务
EXIT_TARGET_MISMATCH = 78  # EX_CONFIG：实际 target 与 manifest 声明不一致/不可判定

# 兼容缝：既有调用点/测试以 ``launch.write_manifest`` 为落盘入口；正式路径用
# ``write_manifest_checked`` 以区分"授权拒绝"与"落盘失败"。
__all__ = [
    "EXIT_AUTH_DENIED",
    "EXIT_TARGET_MISMATCH",
    "main",
    "write_manifest",
    "write_manifest_checked",
]

_SERVICES = {
    "web": "llm_loop.web",
    "feishu": "llm_loop.feishu",
    "learning": "llm_loop.learning_runtime",
    "wecom": "llm_loop.wecom",  # M0-7: 企微智能机器人桥（runpy 以 __main__ 执行入口）
}


def _raise_web_fd_soft_limit() -> None:
    """Give the Web process headroom for concurrent event-log and HTTP handles.

    The managed macOS launchd default is commonly 256; raising only this
    process's soft limit does not change system-wide policy or hard limits.
    """
    try:
        import resource
    except ImportError:  # Windows has no resource module.
        return
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if soft == resource.RLIM_INFINITY:
            return
        target = 1024 if hard == resource.RLIM_INFINITY else min(1024, hard)
        if target <= soft:
            return
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
        print(f"[runtime-launch] web nofile soft limit: {soft} -> {target}", file=sys.stderr)
    except (OSError, ValueError) as exc:
        # A platform-imposed cap is not a reason to block Web startup.
        print(f"[runtime-launch] web nofile limit unchanged: {type(exc).__name__}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="llm_loop.runtime.launch")
    parser.add_argument("service", choices=sorted(_SERVICES))
    parser.add_argument("--model", help="显式 model override（最高优先级，被记录）")
    parser.add_argument("--port", help="显式端口 override")
    parser.add_argument("--config", help="显式 runtime.toml 路径（不存在则拒绝启动）")
    parser.add_argument("--dry-run", action="store_true", help="只打印 effective 配置，不启动服务")
    args = parser.parse_args(argv)

    cli: dict[str, str] = {}
    if args.model:
        cli["LLM_MODEL"] = args.model
    if args.port:
        cli["WEB_PORT"] = args.port

    ec = resolve_effective(args.service, cli, config_file=args.config)
    # Identity consumes the resolved snapshot without first mutating process-global env.
    identity_env = legacy_env_snapshot(ec)
    report = check_identity(
        mode=ec.values.get("RUNTIME_IDENTITY_MODE") or None,
        env=identity_env,
    )
    print(f"[runtime-launch] service={args.service} identity_ok={report.ok} "
          f"runtime_root={ec.runtime_root} config_file={ec.config_file}", file=sys.stderr)
    if ec.ignored_shell_env:
        print(f"[runtime-launch] ignored shell env (not authoritative): "
              f"{sorted(ec.ignored_shell_env)}", file=sys.stderr)

    if args.dry_run:
        import json
        print(json.dumps(ec.to_summary(), ensure_ascii=False, indent=2))
        # R3: dry-run 同步预览将写入的 manifest（不落盘，仅展示）
        print(json.dumps(build_manifest(args.service, ec, report),
                         ensure_ascii=False, indent=2))
        return 0

    if args.service == "web":
        _raise_web_fd_soft_limit()
    # R3: 启动即写 manifest（身份 + 配置指纹 + providers source/effective hashes 的唯一事实源）
    manifest = build_manifest(args.service, ec, report)

    # V12-C4 启动门禁：授权拒绝必须发生在**任何** service 初始化之前，且必须非零退出。
    # 历史缺口：拒绝时 mf_path=None 却仍 runpy.run_module(...)——"明确只读"只保护了
    # manifest，engine 仍会按自己的数据根写生产 data（2026-12-04 探针实测 rc=0 且
    # llm_loop.web 已启动）。此处拒绝路径零 env 投影、零 audit 探测、零落盘。
    deny = authorize_manifest_write(manifest, report.data_dir)
    if deny:
        print(f"[runtime-launch][MANIFEST_WRITE_DENIED] service={args.service} "
              f"data_dir={report.data_dir} reasons={'; '.join(deny)} "
              f"action=refuse_to_start exit={EXIT_AUTH_DENIED}", file=sys.stderr)
        return EXIT_AUTH_DENIED

    apply_to_environ(ec)
    # 实际 target 与 manifest 声明一致性：身份视图（LFL_WORKSPACE_ROOT/cwd）与引擎视图
    # （实际加载包根 + 生效 env）不同源时可能指向不同数据根——声明即失真，必须拒启动。
    target_reasons = engine_target_reasons(manifest)
    if target_reasons:
        print(f"[runtime-launch][ENGINE_TARGET_MISMATCH] service={args.service} "
              f"data_dir={report.data_dir} reasons={'; '.join(target_reasons)} "
              f"action=refuse_to_start exit={EXIT_TARGET_MISMATCH}", file=sys.stderr)
        return EXIT_TARGET_MISMATCH
    for warning in engine_data_root_warnings(manifest):
        print(f"[runtime-launch][DATA_ROOT_WARNING] service={args.service} {warning}",
              file=sys.stderr)

    # V12-C7 F3：实际写方根一致性——与 web/checked 入口共用同一 ``writer_root_gate``
    # （不重复实现、不放宽、不静默重绑），且必须在**任何**持久写（audit 探测 /
    # manifest 落盘）之前裁决。隔离实例分裂或不可判定 ⇒ 非零退出、零 service 初始化；
    # 受管绑定实例只进诊断（不误拦合法受管双根/升级入口）。
    try:
        gate_reasons, gate_diagnostics = writer_root_gate(manifest, report.data_dir)
    except Exception as exc:  # noqa: BLE001 — 判定不可得 ⇒ fail-closed 拒启动
        gate_reasons = [f"writer_root_gate_unavailable err={type(exc).__name__}"]
        gate_diagnostics = []
    for note in gate_diagnostics:
        print(f"[runtime-launch][DATA_ROOT_SPLIT] service={args.service} {note}",
              file=sys.stderr)
    if gate_reasons:
        print(f"[runtime-launch][WRITER_ROOT_SPLIT] service={args.service} "
              f"data_dir={report.data_dir} reasons={'; '.join(gate_reasons)} "
              f"action=refuse_to_start exit={EXIT_TARGET_MISMATCH}", file=sys.stderr)
        return EXIT_TARGET_MISMATCH

    manifest["audit_write_health"] = probe_audit_write(Path(report.data_dir) / "audit")
    mf_path: Path | None = None
    write_reasons: list = []
    try:
        mf_path, write_reasons = write_manifest_checked(manifest, report.data_dir)
    except Exception as exc:  # noqa: BLE001 — 观测落盘故障 ≠ 授权拒绝：R3 fail-open 不阻断启动
        print(f"[runtime-launch][MANIFEST_WRITE_FAILED] service={args.service} "
              f"data_dir={report.data_dir} err={type(exc).__name__}: {exc} "
              f"action=continue_without_record", file=sys.stderr)
    if write_reasons:
        # 写时授权翻转（TOCTOU）：落盘被拒 → 服务同样不得启动。
        print(f"[runtime-launch][MANIFEST_WRITE_DENIED] service={args.service} "
              f"data_dir={report.data_dir} stage=write "
              f"reasons={'; '.join(write_reasons)} "
              f"action=refuse_to_start exit={EXIT_AUTH_DENIED}", file=sys.stderr)
        return EXIT_AUTH_DENIED
    if mf_path is None:
        print(f"[runtime-launch][MANIFEST_NOT_PERSISTED] service={args.service} "
              f"data_dir={report.data_dir} action=continue_without_record",
              file=sys.stderr)
    print(f"[runtime-launch] manifest: {mf_path} "
          f"config_hash={manifest['config_hash'][:12]}", file=sys.stderr)
    # Root-owned git 2.98 anchor: keep this service and every child tool
    # independent of whatever PATH order the caller shell happened to have.
    os.environ["PATH"] = with_git_anchor(os.environ.get("PATH"))
    runpy.run_module(_SERVICES[args.service], run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
