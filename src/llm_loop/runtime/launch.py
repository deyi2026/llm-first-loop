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
import runpy
import sys
from pathlib import Path

from .audit_health import probe_audit_write
from .identity import check_identity
from .manifest import build_manifest, write_manifest
from .resolver import apply_to_environ, legacy_env_snapshot, resolve_effective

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
    apply_to_environ(ec)
    # R3: 启动即写 manifest（身份 + 配置指纹 + providers source/effective hashes 的唯一事实源）
    manifest = build_manifest(args.service, ec, report)
    manifest["audit_write_health"] = probe_audit_write(Path(report.data_dir) / "audit")
    mf_path = write_manifest(manifest, report.data_dir)
    print(f"[runtime-launch] manifest: {mf_path} "
          f"config_hash={manifest['config_hash'][:12]}", file=sys.stderr)
    runpy.run_module(_SERVICES[args.service], run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
