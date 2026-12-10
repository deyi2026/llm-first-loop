#!/usr/bin/env python3
"""V12-D2-04 隔离候选装配（隔离构建）——只装配、只打印计划。

绝不启动服务、绝不执行预检、绝不连接生产、绝不写生产任何文件、绝不提交/合并/部署。
本脚本没有「启动」代码路径：预检与启动命令只被打印出来，由人在门禁全部满足后另行执行。

用法（门禁全部满足后由 D2 执行；本轮只跑 --self-test）：

    python3 v12d2_04_stage_isolation.py \
        --candidate-root <最终组合候选 worktree 绝对路径> \
        --composition-manifest <C6/B8 冻结的 {relpath: sha256} JSON> \
        --dist <已批准构建产物 webui/dist 绝对路径> \
        --iso-root <隔离根绝对路径> \
        --production-root /Users/<user>/Project/llm-first-loop-mirror \
        --port 8917

装配内容（全部在隔离根内）：
  1. fail-closed 前置：候选形状 / 组合指纹 / webui 源绑定 / 隔离根与生产不相交 / 端口空闲 /
     候选内无符号链接 / 复制后 src+webui 内无凭证文件；
  2. 允许名单复制候选代码到 <iso>/code（顶层只复制 src/pyproject.toml/docs/skills/methods/
     tests/scripts/webui；绝不复制 data/.env/runtime.toml/.git/node_modules）；
  3. 写权威 <iso>/runtime/runtime.toml（闭式 schema）与 <iso>/runtime/.env（仅非 schema 键 +
     隔离专用随机凭据，含 V12-C28 D3 隔离假模型 LLM_API_KEY/LLM_BASE_URL/LLM_MODEL）；
  4. 打印启动环境（env -i 白名单）、假模型 stub 命令、C4 只读预检命令、launch 命令 —— 不执行。

V12-C28（D2-25 实测 official_path_defects）修复：
  D1 --python 不得 resolve()（venv 解释器是符号链接，resolve() 丢失 pyvenv.cfg 语义）；
  D2 launch env 补 LFL_WORKSPACE_ALLOWED_ROOTS=<iso>/workspace；
  D3 隔离假模型：loopback stub（--fake-model-stub 提供的现有 stub）+ 随机隔离 token，
     凭据只入 <iso>/runtime/.env（0600），不进回执/打印/日志。

事实来源（只读核验）：runtime/resolver.py（TOML_SCHEMA 闭式 schema、dotenv/toml 权威、
shell 导出被记入 ignored_shell_env）、runtime/launch.py（--config；拒绝即非零退出）、
web/__init__.py:618-703（load_env_file → B6 闸 → 写盘 → gate2 → build_engine）、
web/auth.py:193-242（pbkdf2_sha256$iterations$salt$digest；密码 ≥12 字符）、
webui/scripts/build-with-source-binding.mjs（git ls-files 指纹）、
tests/unit/test_truncation_joint_e2e.py:793-815（B7 隔离 env：清除 ambient 数据面指针）。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

CODE_ALLOWLIST = ("src", "pyproject.toml", "docs", "skills", "methods", "tests", "scripts", "webui")
IGNORE_NAMES = {".git", "node_modules", "__pycache__", ".venv", "venv", ".env", "dist"}
IGNORE_SUFFIXES = (".pyc",)
FORBIDDEN_NAMES = (".env", "providers.json", "providers.local.json")
FORBIDDEN_SUFFIXES = (".pem",)
SECRET_MARKERS = ("API_KEY", "SECRET", "TOKEN", "PASSWORD", "FEISHU_APP_ID", "WECHAT_BOT_ID", "CODEARTS_")
NEVER_SET = ("DATA_DIR", "LFL_DATA_DIR", "LFL_FLEET_WORKSPACE_ROOT", "LFL_ALLOW_RUNTIME_OVERRIDE")
PASSWORD_ITERATIONS = 600_000
FAKE_MODEL_ID = "iso-fake-model"
FAKE_MODEL_STUB_NAME = "fake_model_stub.py"


class StageDenied(RuntimeError):
    """装配前置不满足：fail-closed，已创建的隔离根会被删除。"""


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def _lsof_listening(port: int) -> str:
    try:
        proc = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except Exception:  # noqa: BLE001
        return "unknown"
    if proc.returncode not in (0, 1):
        return "unknown"
    return "listening" if proc.stdout.strip() else "free"


def _production_port(prod: Path) -> int | None:
    for name, pattern in (("runtime.toml", r"^\s*port\s*=\s*(\d+)"), (".env", r"^WEB_PORT\s*=\s*(\d+)")):
        path = prod / name
        if not path.is_file():
            continue
        found = re.search(pattern, path.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
        if found:
            return int(found.group(1))
    return None


def _tracked_webui_fingerprint(code_root: Path) -> tuple[str, int]:
    """与 build-with-source-binding.mjs / runtime/webui_provenance.py 同算法（git ls-files）。"""
    out = subprocess.run(
        ["git", "-C", str(code_root), "ls-files", "-z", "--", "webui"],
        check=True, capture_output=True, timeout=30,
    ).stdout
    tracked = sorted(rel for rel in out.split(b"\0") if rel)
    if not tracked:
        raise StageDenied("webui 源绑定：候选没有受 git 跟踪的 webui 文件")
    source_root = (code_root / "webui").resolve()
    checksum = hashlib.sha256()
    for rel in tracked:
        path = code_root / rel.decode("utf-8")
        if not path.is_file() or not path.resolve().is_relative_to(source_root):
            raise StageDenied(f"webui 源绑定：受跟踪输入不可用或逃逸 webui/：{rel!r}")
        checksum.update(rel)
        checksum.update(b"\0")
        checksum.update(hashlib.sha256(path.read_bytes()).digest())
        checksum.update(b"\0")
    return checksum.hexdigest(), len(tracked)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def hash_login_password(password: str, iterations: int = PASSWORD_ITERATIONS) -> str:
    """web/auth.py:201-212 的逐字格式（pbkdf2_sha256$iterations$salt$digest）。"""
    if len(password) < 12:
        raise StageDenied("隔离登录密码至少 12 个字符")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64(salt)}${_b64(digest)}"


def verify_login_password(password: str, encoded: str) -> bool:
    scheme, raw_iterations, raw_salt, raw_digest = encoded.split("$", 3)

    def _dec(value: str) -> bytes:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

    if scheme != "pbkdf2_sha256":
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), _dec(raw_salt), int(raw_iterations))
    return actual == _dec(raw_digest)


def _verify_manifest(cand: Path, manifest: dict[str, str]) -> None:
    if not manifest:
        raise StageDenied("组合指纹为空")
    for rel, expected in manifest.items():
        path = cand / rel
        if not path.is_file():
            raise StageDenied(f"组合指纹：文件缺失 {rel}")
        actual = _sha256_file(path)
        if actual != expected:
            raise StageDenied(f"组合指纹：sha256 不一致 {rel} expected={expected[:12]} actual={actual[:12]}")
    for prefix in ("src/", "webui/src/"):
        root = cand / prefix.rstrip("/")
        on_disk = {
            str(p.relative_to(cand))
            for p in root.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
        }
        declared = {rel for rel in manifest if rel.startswith(prefix)}
        if on_disk != declared:
            raise StageDenied(
                f"组合指纹：{prefix} 文件集合与指纹不一致 "
                f"extra={sorted(on_disk - declared)[:5]} missing={sorted(declared - on_disk)[:5]}"
            )


def _assert_no_symlinks(cand: Path) -> None:
    for entry in CODE_ALLOWLIST:
        base = cand / entry
        if not base.exists():
            continue
        items = [base] if base.is_file() else list(base.rglob("*"))
        for item in items:
            if item.is_symlink():
                raise StageDenied(f"候选含符号链接（拒绝复制，避免指向生产）：{item}")


def _copy_code(cand: Path, dst: Path) -> None:
    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in IGNORE_NAMES or n.endswith(IGNORE_SUFFIXES)}

    dst.mkdir(parents=True)
    for entry in CODE_ALLOWLIST:
        src = cand / entry
        if not src.exists():
            continue
        target = dst / entry
        if src.is_dir():
            shutil.copytree(src, target, ignore=_ignore, symlinks=False)
        else:
            shutil.copy2(src, target)


def _assert_no_credentials(code_root: Path) -> None:
    for sub in ("src", "webui"):
        base = code_root / sub
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if path.name in FORBIDDEN_NAMES or path.name.startswith(".env.") or path.suffix in FORBIDDEN_SUFFIXES:
                raise StageDenied(f"复制后的 {sub}/ 内出现凭证类文件：{path}")


def stage(args: argparse.Namespace) -> dict:
    cand = Path(args.candidate_root).expanduser().resolve()
    dist = Path(args.dist).expanduser().resolve()
    iso = Path(args.iso_root).expanduser().resolve()
    prod = Path(args.production_root).expanduser().resolve()
    port = int(args.port)

    # ── 前置（全部 fail-closed）──
    if not cand.is_dir() or not (cand / "src" / "llm_loop").is_dir():
        raise StageDenied(f"候选 code root 形状不对（需含 src/llm_loop）：{cand}")
    for required in ("pyproject.toml", "webui/package.json"):
        if not (cand / required).is_file():
            raise StageDenied(f"候选缺 {required}")
    if not (cand / ".git").exists():
        raise StageDenied("候选必须是 git worktree（webui 源绑定与 git_head 依赖 git ls-files）")
    manifest = json.loads(Path(args.composition_manifest).read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise StageDenied("组合指纹必须是 {relpath: sha256} JSON 对象")
    _verify_manifest(cand, manifest)
    if not (dist / "index.html").is_file() or not (dist / ".lfl-webui-source.json").is_file():
        raise StageDenied(f"构建产物缺 index.html 或 .lfl-webui-source.json：{dist}")
    binding = json.loads((dist / ".lfl-webui-source.json").read_text(encoding="utf-8"))
    fp, count = _tracked_webui_fingerprint(cand)
    if binding.get("source_sha256") != fp or binding.get("tracked_files") != count:
        raise StageDenied(
            f"构建产物源绑定与候选不一致 bundle={str(binding.get('source_sha256'))[:16]}/"
            f"{binding.get('tracked_files')} source={fp[:16]}/{count}"
        )
    if not prod.is_dir():
        raise StageDenied(f"生产根不存在：{prod}")
    for guard in (prod, prod / "data"):
        if _within(iso, guard) or _within(guard, iso) or iso == cand:
            raise StageDenied(f"隔离根与生产/候选路径相交：iso={iso} guard={guard}")
    if iso.exists() and (not iso.is_dir() or any(iso.iterdir())):
        raise StageDenied(f"隔离根必须不存在或为空目录：{iso}")
    state = _lsof_listening(port)
    if state != "free":
        raise StageDenied(f"端口 {port} 非空闲（lsof={state}）；启动前必须重新核空闲")
    prod_port = _production_port(prod)
    if prod_port is None:
        raise StageDenied("生产端口不可判定（fail-closed）")
    if prod_port == port:
        raise StageDenied(f"候选端口与生产端口相同：{port}")
    _assert_no_symlinks(cand)
    # V12-C28 D3：隔离假模型 stub（采用现有 loopback stub；不复制任何生产凭据）。
    stub_src = Path(args.fake_model_stub).expanduser().resolve()
    if not stub_src.is_file() or stub_src.is_symlink():
        raise StageDenied(f"--fake-model-stub 必须是普通文件（非符号链接）：{stub_src}")
    try:
        stub_text = stub_src.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise StageDenied(f"--fake-model-stub 不可读：{exc}") from exc
    if any(marker in stub_text for marker in SECRET_MARKERS):
        raise StageDenied("--fake-model-stub 含凭证类标记（拒绝装配，避免凭据进隔离根）")
    stub_port = int(args.fake_model_port)
    if stub_port == port:
        raise StageDenied(f"假模型 stub 端口与候选端口相同：{stub_port}")
    if prod_port is not None and stub_port == prod_port:
        raise StageDenied(f"假模型 stub 端口与生产端口相同：{stub_port}")
    stub_state = _lsof_listening(stub_port)
    if stub_state != "free":
        raise StageDenied(f"假模型 stub 端口 {stub_port} 非空闲（lsof={stub_state}）")

    # ── 装配（任何失败都删除已创建的隔离根）──
    created = not iso.exists()
    try:
        code = iso / "code"
        runtime = iso / "runtime"
        data = runtime / "data"
        dsh = iso / "dsh"
        _copy_code(cand, code)
        (code / "webui" / "dist").mkdir(parents=True, exist_ok=True)
        shutil.copytree(dist, code / "webui" / "dist", dirs_exist_ok=True)
        _assert_no_credentials(code)
        for directory in (runtime, data, iso / "config", iso / "workspace", iso / "host-grant",
                          dsh / "sessions", iso / "home", iso / "tmp", iso / "evidence"):
            directory.mkdir(parents=True, exist_ok=True)
        (runtime / "runtime.toml").write_text(
            "# V12-D2-04 隔离候选权威配置（闭式 schema；凭证禁止入内）\n"
            "[runtime]\n"
            f'data_dir = "{data}"\n'
            f'lfl_data_dir = "{data}"\n'
            'identity_mode = "enforce"\n\n'
            "[web]\n"
            'host = "127.0.0.1"\n'
            f"port = {port}\n\n"
            "[tools]\n"
            f'dsh_home = "{dsh}"\n\n'
            "[dsh]\n"
            f'home = "{dsh}"\n'
            f'sessions_root = "{dsh / "sessions"}"\n\n'
            "[interop]\n"
            "wakeup = false\n",
            encoding="utf-8",
        )
        password = args.password or secrets.token_urlsafe(18)
        # V12-C28 D3：隔离专用随机 token（非生产凭据）+ loopback stub base_url。
        llm_api_key = secrets.token_urlsafe(32)
        fake_base_url = f"http://127.0.0.1:{stub_port}/v1"
        api_key = secrets.token_urlsafe(32)
        password_hash = hash_login_password(password)
        if not verify_login_password(password, password_hash):
            raise StageDenied("隔离登录哈希自检失败")
        env_file = runtime / ".env"
        env_file.write_text(
            "# V12-D2-04 隔离 .env：仅非 schema 键 + 隔离专用随机凭据（与生产无关）\n"
            "WEB_AUTH_REQUIRE=1\n"
            f"WEB_API_KEY={api_key}\n"
            f"WEB_LOGIN_PASSWORD_HASH={password_hash}\n"
            "# V12-C28 D3：隔离假模型（随机隔离 token + loopback stub；与生产无关）\n"
            f"LLM_API_KEY={llm_api_key}\n"
            f"LLM_BASE_URL={fake_base_url}\n"
            f"LLM_MODEL={FAKE_MODEL_ID}\n",
            encoding="utf-8",
        )
        env_file.chmod(0o600)
        stub_dst = runtime / FAKE_MODEL_STUB_NAME
        shutil.copyfile(stub_src, stub_dst)
        stub_dst.chmod(0o600)
        (iso / "evidence" / "isolation_login.txt").write_text(
            f"url=http://127.0.0.1:{port}/login\npassword={password}\napi_key={api_key}\n",
            encoding="utf-8",
        )
        (iso / "evidence" / "isolation_login.txt").chmod(0o600)
    except BaseException:
        if created and iso.exists():
            shutil.rmtree(iso, ignore_errors=True)
        raise

    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(iso / "home"),
        "LANG": os.environ.get("LANG", "en_US.UTF-8"),
        "TMPDIR": str(iso / "tmp"),
        "USER": os.environ.get("USER", ""),
        "TERM": "dumb",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": str(code / "src"),
        "LFL_WORKSPACE_ROOT": str(code),
        "LFL_RUNTIME_ROOT": str(runtime),
        "LFL_ENV_FILE": str(env_file),
        "LFL_DEFAULT_WORKSPACE_ROOT": str(iso / "workspace"),
        "LFL_HOST_GRANT_HOME": str(iso / "host-grant"),
        # V12-C28 D2：LFL_DEFAULT_WORKSPACE_ROOT 不在默认允许根 → WorkspaceNotAllowedError；
        # 显式放行本隔离工作区根（os.pathsep 分隔的绝对路径列表）。
        "LFL_WORKSPACE_ALLOWED_ROOTS": str(iso / "workspace"),
    }
    for key in env:
        if key in NEVER_SET or any(marker in key for marker in SECRET_MARKERS):
            raise StageDenied(f"启动环境出现被禁键：{key}")
    # V12-C28 D1：禁止 resolve()——venv 解释器是符号链接，resolve() 会落到基础解释器
    # （uv cpython），丢失 pyvenv.cfg 语义 → import fastapi/uvicorn rc=1。
    python = os.path.abspath(os.path.expanduser(str(args.python)))
    if not os.path.isfile(python) or not os.access(python, os.X_OK):
        raise StageDenied(f"--python 不是可执行文件：{python}")
    precheck = code / "scripts" / "v12c4_isolation_precheck.py"
    if not precheck.is_file():
        raise StageDenied(f"组合内缺 C4 预检脚本：{precheck}")
    env_prefix = " ".join(f"{k}={v}" for k, v in env.items())
    receipt = {
        "candidate_root": str(cand),
        "composition_manifest_sha256": _sha256_file(Path(args.composition_manifest)),
        "webui_source_binding": {"source_sha256": fp, "tracked_files": count},
        "iso_root": str(iso),
        "code_root": str(code),
        "runtime_root": str(runtime),
        "data_dir": str(data),
        "port": port,
        "production_root": str(prod),
        "production_port": prod_port,
        "launch_env": env,
        "never_set": list(NEVER_SET),
        "precheck_command": (
            f"cd {runtime} && env -i {env_prefix} {python} {precheck} --service web "
            f"--expected-code-root {code} --expected-data-dir {data} --port {port} "
            f"--production-root {prod} --json"
        ),
        "launch_command": (
            f"cd {runtime} && env -i {env_prefix} {python} -m llm_loop.runtime.launch web "
            f"--config {runtime / 'runtime.toml'}"
        ),
        "python": python,
        "fake_model": {
            "stub_path": str(stub_dst),
            "stub_sha256": _sha256_file(stub_dst),
            "port": stub_port,
            "base_url": fake_base_url,
            "model": FAKE_MODEL_ID,
            "api_key_recorded": False,
        },
        "stub_command": (
            f"cd {runtime} && env -i PATH={env['PATH']} HOME={env['HOME']} "
            f"TMPDIR={env['TMPDIR']} PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 "
            f"{python} {stub_dst} {stub_port}"
        ),
        "login_password": password,
        "started_service": False,
        "ran_precheck": False,
    }
    # V12-C55 P1 修复：落盘收据不含明文口令——0600 的 evidence/isolation_login.txt 是唯一明文载体；
    # receipt 内存副本保留口令仅供 _print_plan 输出给操作者（与修复前打印行为一致）。
    receipt_for_disk = {k: v for k, v in receipt.items() if k != "login_password"}
    (iso / "evidence" / "stage_receipt.json").write_text(
        json.dumps(receipt_for_disk, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return receipt


def _print_plan(receipt: dict) -> None:
    print("== 启动环境（env -i 白名单；无生产凭据 / 无 DATA_DIR / 无 fleet 指针）==")
    for key, value in receipt["launch_env"].items():
        print(f"{key}={value}")
    print("== 显式不设置 ==")
    print(" ".join(receipt["never_set"]) + " 以及任何 *_API_KEY/SECRET/TOKEN/PASSWORD")
    print("== 隔离假模型 stub（先启动；仅 loopback 127.0.0.1，不连生产）==")
    print(receipt["stub_command"])
    print("== C4 只读预检（先跑；exit 0 才允许启动）==")
    print(receipt["precheck_command"])
    print("== 启动（仅在预检 exit 0 且门禁全部满足后；本脚本不执行）==")
    print(receipt["launch_command"])
    print(f"== 隔离登录口令（仅本次隔离实例）==\n{receipt['login_password']}")


def _cache_dir() -> Path:
    base = Path(os.environ.get("LFL_D2_04_CACHE") or (Path.home() / ".cache"))
    base.mkdir(parents=True, exist_ok=True)
    return base


def self_test() -> int:
    base = Path(tempfile.mkdtemp(prefix="lfl-v12d2-04-selftest-", dir=str(_cache_dir())))
    failures: list[str] = []
    try:
        prod = base / "prod"
        (prod / "data" / "runtime").mkdir(parents=True)
        (prod / "runtime.toml").write_text("[web]\nport = 8903\n", encoding="utf-8")
        cand = base / "candidate"
        (cand / "src" / "llm_loop").mkdir(parents=True)
        (cand / "src" / "llm_loop" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
        (cand / "pyproject.toml").write_text("[project]\nname = 'selftest'\n", encoding="utf-8")
        (cand / "webui" / "src").mkdir(parents=True)
        (cand / "webui" / "package.json").write_text('{"name":"selftest"}\n', encoding="utf-8")
        (cand / "webui" / "src" / "app.ts").write_text("export const a = 1;\n", encoding="utf-8")
        (cand / "webui" / "node_modules" / "junk").mkdir(parents=True)
        (cand / "webui" / "node_modules" / "junk" / "x.js").write_text("1\n", encoding="utf-8")
        for name in ("docs", "skills", "methods", "tests", "scripts"):
            (cand / name).mkdir()
        (cand / "docs" / "ai_rules.lite.md").write_text("version=1\n", encoding="utf-8")
        (cand / "scripts" / "v12c4_isolation_precheck.py").write_text("# stub\n", encoding="utf-8")
        (cand / ".env").write_text("LLM_API_KEY=SHOULD_NOT_BE_COPIED\n", encoding="utf-8")
        (cand / "data").mkdir()
        (cand / "data" / "secret.json").write_text("{}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(cand), "init", "-q"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(cand), "add", "-A"], check=True, capture_output=True)
        manifest = {
            rel: _sha256_file(cand / rel)
            for rel in ("src/llm_loop/__init__.py", "webui/src/app.ts")
        }
        manifest_path = base / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        fp, count = _tracked_webui_fingerprint(cand)
        dist = base / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<!doctype html>\n", encoding="utf-8")
        (dist / ".lfl-webui-source.json").write_text(
            json.dumps({"schema": "lfl-webui-source/v1", "source_sha256": fp, "tracked_files": count}),
            encoding="utf-8",
        )
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free_port = int(probe.getsockname()[1])
        with socket.socket() as probe2:
            probe2.bind(("127.0.0.1", 0))
            stub_port = int(probe2.getsockname()[1])
        link = base / "python-link"
        link.symlink_to(sys.executable)
        stub = base / "fake_model_stub.py"
        stub.write_text("import sys\nprint('stub', sys.argv[1])\n", encoding="utf-8")

        def _args(iso: Path, port: int = free_port) -> argparse.Namespace:
            return argparse.Namespace(
                candidate_root=str(cand), composition_manifest=str(manifest_path), dist=str(dist),
                iso_root=str(iso), production_root=str(prod), port=port,
                python=str(link), password="selftest-password-1234",
                fake_model_stub=str(stub), fake_model_port=stub_port,
            )

        iso = base / "iso"
        receipt = stage(_args(iso))
        env_text = (iso / "runtime" / ".env").read_text(encoding="utf-8")
        llm_key = next(
            line.split("=", 1)[1] for line in env_text.splitlines() if line.startswith("LLM_API_KEY=")
        )
        checks = {
            "code_copied": (iso / "code" / "src" / "llm_loop" / "__init__.py").is_file(),
            "prod_env_not_copied": not (iso / "code" / ".env").exists(),
            "prod_data_not_copied": not (iso / "code" / "data").exists(),
            "node_modules_not_copied": not (iso / "code" / "webui" / "node_modules").exists(),
            "dist_staged": (iso / "code" / "webui" / "dist" / "index.html").is_file(),
            "toml_port": f"port = {free_port}" in (iso / "runtime" / "runtime.toml").read_text(encoding="utf-8"),
            "toml_data_dir": f'data_dir = "{iso / "runtime" / "data"}"' in (iso / "runtime" / "runtime.toml").read_text(encoding="utf-8"),
            "env_hash": "WEB_LOGIN_PASSWORD_HASH=pbkdf2_sha256$600000$" in (iso / "runtime" / ".env").read_text(encoding="utf-8"),
            "env_auth_required": "WEB_AUTH_REQUIRE=1" in (iso / "runtime" / ".env").read_text(encoding="utf-8"),
            "no_data_dir_in_launch_env": not any(k in receipt["launch_env"] for k in NEVER_SET),
            "no_secret_in_launch_env": not any(m in k for k in receipt["launch_env"] for m in SECRET_MARKERS),
            "not_started": receipt["started_service"] is False and receipt["ran_precheck"] is False,
            "d1_python_not_resolved": receipt["python"] == str(link) and str(Path(link).resolve()) != str(link),
            "d2_allowed_roots": receipt["launch_env"].get("LFL_WORKSPACE_ALLOWED_ROOTS") == str(iso / "workspace"),
            "d3_stub_staged": (iso / "runtime" / FAKE_MODEL_STUB_NAME).is_file(),
            "d3_env_fake_model": all(
                marker in env_text
                for marker in ("LLM_API_KEY=", "LLM_BASE_URL=http://127.0.0.1:", f"LLM_MODEL={FAKE_MODEL_ID}")
            ),
            "d3_stub_command": FAKE_MODEL_STUB_NAME in receipt["stub_command"],
            "d3_no_secret_in_receipt": llm_key not in json.dumps(receipt, ensure_ascii=False),
            "hash_self_verify": verify_login_password("selftest-password-1234", hash_login_password("selftest-password-1234")),
        }
        failures += [f"正向断言失败：{k}" for k, ok in checks.items() if not ok]

        def _expect_denied(name: str, mutate) -> None:
            try:
                mutate()
            except StageDenied as exc:
                print(f"[self-test] 拒绝命中 {name}: {exc}")
                return
            failures.append(f"负例未拒绝：{name}")

        _expect_denied("隔离根落在生产内", lambda: stage(_args(prod / "iso-inside")))
        def _dirty_iso() -> None:
            dirty = base / "iso-dirty"
            dirty.mkdir(parents=True)
            (dirty / "x").write_text("1", encoding="utf-8")
            stage(_args(dirty))

        _expect_denied("隔离根非空", _dirty_iso)
        (cand / "src" / "llm_loop" / "__init__.py").write_text("X = 2\n", encoding="utf-8")
        _expect_denied("组合指纹不一致", lambda: stage(_args(base / "iso-manifest")))
        (cand / "src" / "llm_loop" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
        bad_dist = base / "dist-bad"
        shutil.copytree(dist, bad_dist)
        (bad_dist / ".lfl-webui-source.json").write_text(
            json.dumps({"schema": "lfl-webui-source/v1", "source_sha256": "0" * 64, "tracked_files": count}),
            encoding="utf-8",
        )
        bad_args = _args(base / "iso-dist")
        bad_args.dist = str(bad_dist)
        _expect_denied("构建产物源绑定不一致", lambda: stage(bad_args))
        with socket.socket() as busy:
            busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            busy_port = int(busy.getsockname()[1])
            _expect_denied("端口被占用", lambda: stage(_args(base / "iso-port", port=busy_port)))
        bad_stub = base / "bad_stub.py"
        bad_stub.write_text("API_KEY = 'x'\n", encoding="utf-8")
        bad_args = _args(base / "iso-stub-secret")
        bad_args.fake_model_stub = str(bad_stub)
        _expect_denied("假模型 stub 含凭证标记", lambda: stage(bad_args))
        missing_args = _args(base / "iso-stub-missing")
        missing_args.fake_model_stub = str(base / "nope.py")
        _expect_denied("假模型 stub 缺失", lambda: stage(missing_args))
        not_exec = base / "not-exec"
        not_exec.write_text("x", encoding="utf-8")
        ne_args = _args(base / "iso-python")
        ne_args.python = str(not_exec)
        _expect_denied("--python 非可执行", lambda: stage(ne_args))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    if failures:
        for line in failures:
            print(f"[self-test] FAIL {line}", file=sys.stderr)
        return 2
    print("[self-test] PASS：正向装配与全部负例符合（临时目录已删除；未启动任何服务）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="v12d2_04_stage_isolation")
    parser.add_argument("--self-test", action="store_true", help="临时目录自测（不触碰生产；结束后删除）")
    parser.add_argument("--candidate-root")
    parser.add_argument("--composition-manifest")
    parser.add_argument("--dist")
    parser.add_argument("--iso-root")
    parser.add_argument("--production-root")
    parser.add_argument("--port", type=int, default=8917)
    parser.add_argument("--python", default="")
    parser.add_argument("--fake-model-stub", help="现有 loopback 假模型 stub 脚本路径")
    parser.add_argument("--fake-model-port", type=int, default=18925)
    parser.add_argument("--password", default="", help="隔离登录口令（缺省随机生成）")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    missing = [name for name in ("candidate_root", "composition_manifest", "dist", "iso_root", "production_root", "python",
                                 "fake_model_stub")
               if not getattr(args, name)]
    if missing:
        print(f"STAGE_DENIED 缺参数：{missing}", file=sys.stderr)
        return 2
    try:
        receipt = stage(args)
    except StageDenied as exc:
        print(f"STAGE_DENIED {exc}", file=sys.stderr)
        return 2
    _print_plan(receipt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
