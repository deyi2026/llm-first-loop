#!/usr/bin/env python3
"""隔离启动预检（V12-C4，交付 D2）：**先验证再启动**。

只读：不启动任何服务、不写任何文件、不建目录、不做 audit 写探测、不打开任何 socket
（不连接生产服务/数据）。全部结论来自当前进程的真实解析结果，而非 shell 声明。

用法（绝对路径）：

    PYTHONPATH=<candidate>/src python3 scripts/v12c4_isolation_precheck.py \\
        --service web \\
        --expected-code-root /abs/path/to/candidate/worktree \\
        --expected-data-dir /abs/path/to/isolated/data \\
        --port 8917 \\
        --production-root /abs/path/to/production/mirror

退出码：0=全部通过；2=存在 FAIL；3=存在 UNKNOWN（fail-closed，按未通过处理）。

关键事实（2026-12-04 本机实证）：shell 导出的 DATA_DIR/LFL_DATA_DIR 会被 resolver 记入
``ignored_shell_env``（非权威）；隔离根必须写进**隔离 runtime root** 的 .env/runtime.toml，
否则解析结果仍是生产数据根。本脚本核的是解析后的实际根。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

ISOLATION_KEYS = (
    "DATA_DIR", "LFL_DATA_DIR", "LFL_RUNTIME_ROOT", "LFL_WORKSPACE_ROOT",
    "LFL_DEFAULT_WORKSPACE_ROOT", "LFL_FLEET_WORKSPACE_ROOT", "LFL_HOST_GRANT_HOME",
    "PYTHONPATH", "WEB_PORT", "WEB_HOST",
)
AUTHORITATIVE_SOURCES = {
    "dotenv", "runtime_toml", "cli", "shell_override",
}


def _resolved(value: object) -> Path | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        return path.resolve()
    except Exception:  # noqa: BLE001
        return None


def _within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _read_json(path: Path) -> dict | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return raw if isinstance(raw, dict) else None


def _production_port(prod_root: Path) -> int | None:
    for name, pattern in (
        ("runtime.toml", r"^\s*port\s*=\s*(\d+)"),
        (".env", r"^\s*WEB_PORT\s*=\s*(\d+)"),
    ):
        path = prod_root / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        found = re.search(pattern, text, re.MULTILINE)
        if found:
            return int(found.group(1))
    return None


def _lsof_listening(port: int) -> str:
    """只读进程/端口占用事实（lsof，不建立连接）；不可用返回 unknown。"""
    try:
        proc = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except Exception:  # noqa: BLE001
        return "unknown"
    if proc.returncode not in (0, 1):
        return "unknown"
    return "listening" if (proc.stdout or "").strip() else "free"


class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def add(self, cid: str, status: str, detail: str, **extra) -> None:
        item = {"id": cid, "status": status, "detail": detail}
        item.update(extra)
        self.checks.append(item)

    def ok(self) -> bool:
        return all(c["status"] in ("pass", "warn") for c in self.checks)

    def exit_code(self) -> int:
        if any(c["status"] == "fail" for c in self.checks):
            return 2
        if any(c["status"] == "unknown" for c in self.checks):
            return 3
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="v12c4_isolation_precheck")
    parser.add_argument("--service", default="web")
    parser.add_argument("--expected-code-root", required=True)
    parser.add_argument("--expected-data-dir", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--production-root", default="")
    parser.add_argument("--no-production", action="store_true",
                        help="本机无生产实例时显式声明（否则生产不相交判据为 unknown）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    rep = Report()
    expected_code = _resolved(args.expected_code_root)
    expected_data = _resolved(args.expected_data_dir)

    # C01 绝对路径与实际解析根
    if expected_code is None or expected_data is None:
        rep.add("C01_absolute_paths", "fail", "expected code root / data dir 必须是可解析的绝对路径",
                code_root=args.expected_code_root, data_dir=args.expected_data_dir)
        return _emit(rep, args)
    rep.add("C01_absolute_paths", "pass", "绝对路径已解析",
            code_root=str(expected_code), data_dir=str(expected_data))
    if not (expected_code / "src" / "llm_loop").is_dir():
        rep.add("C02_code_root_shape", "fail", "code root 下缺 src/llm_loop",
                code_root=str(expected_code))
    else:
        rep.add("C02_code_root_shape", "pass", "code root 含 src/llm_loop")

    # C03 实际加载模块 + identity
    try:
        import llm_loop
        from llm_loop.runtime.identity import compute_identity
        from llm_loop.runtime.manifest import (
            engine_data_root_warnings,
            engine_target_data_dir,
        )
        from llm_loop.runtime.resolver import legacy_env_snapshot, resolve_effective
    except Exception as exc:  # noqa: BLE001
        rep.add("C03_import", "fail", f"无法导入候选代码：{type(exc).__name__}: {exc}")
        return _emit(rep, args)

    module = Path(llm_loop.__file__).resolve()
    module_ok = _within(module, expected_code / "src")
    rep.add("C03_loaded_module_under_code_root",
            "pass" if module_ok else "fail",
            "实际加载的 llm_loop 必须位于候选 code root/src 下",
            module=str(module), expected=str(expected_code / "src"))

    report = compute_identity()
    rep.add("C04_identity_ok", "pass" if report.ok else "fail",
            "identity 必须通过（shadow 不得作为隔离依据）",
            workspace_root=report.workspace_root, runtime_root=str(report.detail.get("runtime_root", "")),
            identity_mode=report.mode, venv_root=report.venv_root,
            python_executable=report.python_executable)

    # C05 解析后的数据根（权威来源，非 shell 声明）
    ec = resolve_effective(args.service)
    projected_env = legacy_env_snapshot(ec)
    # launch 用 projected env 调 check_identity；这里同口径复核，避免 raw env 视图混淆。
    launch_view = compute_identity(env=projected_env)
    resolved_data = _resolved(projected_env.get("DATA_DIR")) or _resolved(launch_view.data_dir)
    rep.add("C05_resolved_data_dir",
            "pass" if resolved_data == expected_data else "fail",
            "resolver 解析出的数据根必须等于预期隔离根",
            resolved=str(resolved_data), expected=str(expected_data),
            launch_identity_view=launch_view.data_dir,
            raw_env_identity_view=report.data_dir)
    if _resolved(report.data_dir) != resolved_data:
        rep.add("C05b_raw_env_identity_view", "warn",
                "raw env 身份视图与权威解析根不同（任何不经 resolver 的调用方会看到另一个根）",
                raw_env_identity_view=report.data_dir, resolved=str(resolved_data))
    for key in ("DATA_DIR", "LFL_DATA_DIR"):
        source = str(ec.sources.get(key, ""))
        ignored = key in ec.ignored_shell_env
        ok = (source in AUTHORITATIVE_SOURCES or source.startswith("runtime_toml")) and not ignored
        rep.add(f"C06_{key.lower()}_authoritative", "pass" if ok else "fail",
                f"{key} 必须来自隔离 runtime root 的 .env/runtime.toml（shell 导出非权威）",
                source=source or "<unset>", ignored_shell_env=ignored)

    # C07 引擎实际 target（Settings 视图）+ LFL_DATA_DIR 写方视图
    manifest_like = {"data_dir": str(resolved_data or "")}
    engine_view = engine_target_data_dir(projected_env)
    rep.add("C07_engine_target_view",
            "pass" if engine_view == expected_data else "fail",
            "引擎实际写入根（实际加载包根 + 生效 env）必须等于隔离根",
            engine_view=str(engine_view), expected=str(expected_data))
    warnings = engine_data_root_warnings(manifest_like, projected_env)
    rep.add("C08_lfl_data_dir_view", "pass" if not warnings else "fail",
            "LFL_DATA_DIR 写方视图必须与声明根一致（audit/scheduler/interop 落盘面）",
            warnings=warnings)

    # C09 隔离根自身状态：非受管、无存活持有者、runtime 非 symlink
    rt_dir = expected_data / "runtime"
    if rt_dir.is_symlink():
        rep.add("C09_runtime_dir_not_symlink", "fail", "隔离根 runtime/ 不得是 symlink",
                path=str(rt_dir))
    else:
        rep.add("C09_runtime_dir_not_symlink", "pass", "runtime/ 非 symlink")
    deployment = _read_json(rt_dir / "managed_service_deployment.json") if rt_dir.is_dir() else None
    if deployment:
        rep.add("C10_root_not_managed", "fail",
                "隔离根内存在受管部署记录——该根是受管身份根，不是隔离根",
                code_root=deployment.get("code_root"), runtime_root=deployment.get("runtime_root"))
    else:
        rep.add("C10_root_not_managed", "pass", "隔离根无受管部署记录")

    # C11 生产路径不相交
    prod_root = None if args.no_production or not args.production_root else _resolved(args.production_root)
    prod_data_candidates: set[Path] = set()
    if args.no_production:
        rep.add("C11_production_disjoint", "warn", "已显式声明本机无生产实例；未核生产不相交")
    elif not args.production_root:
        rep.add("C11_production_disjoint", "unknown",
                "未提供 --production-root：生产不相交无法判定（fail-closed）")
    elif prod_root is None:
        rep.add("C11_production_disjoint", "unknown", "production root 不可解析")
    else:
        prod_data_candidates = {prod_root / "data"}
        dep = _read_json(prod_root / "data" / "runtime" / "managed_service_deployment.json")
        if dep:
            for key in ("code_root", "runtime_root"):
                cand = _resolved(dep.get(key))
                if cand is not None:
                    prod_data_candidates.add(cand / "data")
        for name in ("runtime_manifest.json", f"runtime_manifest.{args.service}.json"):
            man = _read_json(prod_root / "data" / "runtime" / name)
            cand = _resolved(man.get("data_dir")) if man else None
            if cand is not None:
                prod_data_candidates.add(cand)
        problems = []
        for prod_data in sorted(prod_data_candidates):
            if _within(expected_data, prod_data) or _within(prod_data, expected_data):
                problems.append(f"overlap with {prod_data}")
        if _within(expected_data, prod_root) and _within(expected_data, prod_root / "data"):
            problems.append("isolated data dir inside production data")
        rep.add("C11_production_disjoint", "fail" if problems else "pass",
                "隔离数据根与生产数据根必须互不包含",
                isolated=str(expected_data),
                production_roots=[str(p) for p in sorted(prod_data_candidates)],
                problems=problems)

        # C12 端口独立（只读 lsof，不连接）
        prod_port = _production_port(prod_root)
        if prod_port is None:
            rep.add("C12_port_independent", "unknown", "生产端口不可判定（fail-closed）")
        elif prod_port == args.port:
            rep.add("C12_port_independent", "fail",
                    "候选端口与生产端口相同", production_port=prod_port, candidate_port=args.port)
        else:
            rep.add("C12_port_independent", "pass",
                    "候选端口与生产端口不同", production_port=prod_port, candidate_port=args.port,
                    candidate_port_state=_lsof_listening(args.port),
                    production_port_state=_lsof_listening(prod_port))

    # C13 环境白名单：隔离相关键不得指向生产
    pointers = {}
    for key in ISOLATION_KEYS:
        raw = str(projected_env.get(key, "") or "").strip()
        if not raw:
            continue
        for part in raw.split(os.pathsep) if key == "PYTHONPATH" else [raw]:
            resolved = _resolved(part)
            if resolved is not None:
                pointers.setdefault(key, []).append(str(resolved))
    override = str(projected_env.get("LFL_ALLOW_RUNTIME_OVERRIDE", "")).strip()
    rep.add("C13_env_pointers_listed", "pass",
            "隔离相关 env 已解析列出", pointers=pointers,
            allow_runtime_override=override or "<unset>")
    if override == "1":
        rep.add("C13b_no_shell_override", "fail",
                "LFL_ALLOW_RUNTIME_OVERRIDE=1 会让 shell env 覆盖权威配置，隔离预检拒绝")
    else:
        rep.add("C13b_no_shell_override", "pass", "未启用 shell 覆盖")

    # C13c 数据面 ambient 指针不得落进生产（audit/scheduler/fleet/grant 账本等写方）
    data_plane_keys = (
        "LFL_DEFAULT_WORKSPACE_ROOT", "LFL_FLEET_WORKSPACE_ROOT", "LFL_HOST_GRANT_HOME",
    )
    if prod_root is None:
        rep.add("C13c_no_production_data_plane_pointers", "unknown",
                "生产根不可判定：数据面 ambient 指针无法核（fail-closed）")
    else:
        leaks = []
        for key in data_plane_keys:
            for raw in pointers.get(key, []):
                path = Path(raw)
                if any(_within(path, cand) for cand in prod_data_candidates) or _within(path, prod_root):
                    leaks.append(f"{key}={path}")
        rep.add("C13c_no_production_data_plane_pointers", "fail" if leaks else "pass",
                "数据面 ambient 指针不得落进生产根/生产数据根（未设置或指向隔离区）",
                leaks=leaks, production_root=str(prod_root))

    mode = str(projected_env.get("RUNTIME_IDENTITY_MODE", "")).strip().lower()
    rep.add("C14_identity_mode", "pass" if mode == "enforce" else "warn",
            "建议 RUNTIME_IDENTITY_MODE=enforce（预检已独立核 identity，但 enforce 可在启动时再拦一次）",
            mode=mode or "<default:shadow>")

    rep.add("C15_no_side_effects", "pass",
            "本预检只读：未启动服务、未写文件、未建目录、未打开 socket（不连接生产服务/数据）")
    return _emit(rep, args)


def _emit(rep: Report, args) -> int:
    payload = {
        "ok": rep.ok(),
        "exit_code": rep.exit_code(),
        "service": args.service,
        "checks": rep.checks,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for check in rep.checks:
            extra = {k: v for k, v in check.items() if k not in ("id", "status", "detail")}
            print(f"[{check['status'].upper():7}] {check['id']}: {check['detail']}"
                  + (f" | {json.dumps(extra, ensure_ascii=False)}" if extra else ""))
        print(f"OVERALL ok={payload['ok']} exit={payload['exit_code']}")
    return rep.exit_code()


if __name__ == "__main__":
    raise SystemExit(main())
