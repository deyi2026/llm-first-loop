"""基础工具 2: 执行命令（design.md 模块 D / FR-TOOL-01）.

灾难性安全校验在 ToolRegistry.execute 包裹内完成（FR-SAFE-01），
工具自身只做真实执行与如实结果构造。
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import os
import shlex
import shutil
import signal
import stat
import subprocess
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from llm_loop.core.command_scope_guard import check_command_scope
from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.core.run_context import (
    current_evidence_shadow_enabled,
    current_session_id,
    current_task_execution,
    current_write_scope,
    dispatch_ci_workspace,
    dispatch_operation_id,
    register_dispatch_job,
    workspace_base,
)
from llm_loop.core.write_scope import write_scope_audit_record_unverified

# P2-8（Rule28 修复轮）: held-out 读侧封条——命令串字面片段拒绝。
# sealed_paths 为独立叶子模块（仅 stdlib + 惰性 run_context），无循环导入风险；
# 与 read_file/search_files/edit_file 等既有封条接线同模式。
from llm_loop.sealed_paths import sealed_command_reason
from llm_loop.tools.builtin import macos_tty
from llm_loop.tools.builtin.job_registry import JobDurabilityError, JobLimitExceeded, JobRegistry

# P2-2/P2-3（安全建议书 2026-10-25）: argv 结构化执行 + 提权令牌覆盖守卫阻断。
# 置于顶层第一方 import 块安全：safety/escalation 均为独立叶子模块，此处仅类型与工具类。
from llm_loop.tools.escalation import EscalationStore, HostCapabilityGrantStore
from llm_loop.tools.review_gate import (
    REVIEW_GATE_OBLIGATION,
    classify_review_gate_command,
    is_read_only_probe,
    review_gate_note,
)
from llm_loop.tools.safety import BlockDecision, CatastrophicGuard
from llm_loop.tools.source_recovery_contract import (
    SHARED_SOURCE_RECOVERY_CONTRACT,
    SourceRecoveryKind,
    source_recovery_guidance,
)
from llm_loop.workspace.worktree_isolation import (
    WorktreeIsolationError,
    WorktreeLease,
    format_release_note,
    prepare_worktree,
    release_worktree,
)

_argv_logger = logging.getLogger(__name__)


def _open_pinned_host_grant_file(ctx: dict) -> int:
    """Pin the approved inode before bwrap; reject symlink or byte changes.

    Caller closes the fd after process spawn. The child bwrap inherits this
    fd and uses its procfs path as the bind source, never the mutable pathname.
    """
    path = str(ctx["canonical_path"])
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("grant target is not a regular file")
        if (info.st_dev, info.st_ino) != (ctx["st_dev"], ctx["st_ino"]):
            raise ValueError("grant target inode changed before execution")
        with os.fdopen(os.dup(fd), "rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != ctx["expected_file_sha256"]:
            raise ValueError("grant target bytes changed before execution")
        os.lseek(fd, 0, os.SEEK_SET)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _pin_bwrap_bind_source(argv: list[str], canonical_path: str, fd: int) -> list[str]:
    """Replace only the validated single-file bind SOURCE, not its target."""
    if not argv or argv[0] != "bwrap":
        raise ValueError("host-grant pinned fd requires bwrap")
    hits = [
        i + 1 for i in range(len(argv) - 2)
        if argv[i] in ("--bind", "--ro-bind")
        and argv[i + 1] == canonical_path and argv[i + 2] == canonical_path
    ]
    if len(hits) != 1:
        raise ValueError("host-grant exact file bind missing or ambiguous")
    result = list(argv)
    result[hits[0]] = f"/proc/self/fd/{fd}"
    return result


def _verify_host_grant_file(ctx: dict) -> None:
    """sandbox-exec 后端（EVO-20261115-488367d4 P0-1）：spawn 前即时复验授权文件.

    与 FD 固定同一套校验（O_NOFOLLOW + regular + inode + sha256），但不保留
    fd——sandbox-exec 无 FD 传递通道，写授权经 Seatbelt writable_roots 路径名
    生效；校验到 Popen 前一刻，残余竞态由 Seatbelt 写域兜底（symlink 指向
    可写根外的目标仍会被 profile 拒绝写入）。
    """
    fd = _open_pinned_host_grant_file(ctx)
    os.close(fd)

# EVO-20260814-61a52baf: 执行环境清洗（Harness defensive-patterns #6）
# 不给不可信输出 ambient environment：密钥类环境变量一律剔除，白名单基础键强制保留，
# 其余非敏感键保留（避免破坏 git/ssh/代理等正常功能，零回归）。
_ENV_WHITELIST = frozenset(
    {
        "PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SHELL",
        "USER", "LOGNAME", "TERM", "TMPDIR", "HOSTNAME", "PWD",
        "SSH_AUTH_SOCK",  # agent socket 路径（非密钥），保留以支持 ssh/git agent
    }
)
# 密钥类模式（大小写不敏感，子串匹配）
_ENV_BLOCK_PATTERNS = (
    "API_KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD",
    "PRIVATE_KEY", "CREDENTIAL", "ACCESS_KEY", "SESSION_KEY", "BEARER",
)
# 控制面 capability metadata（review R3 P0-1）：非密钥但 agent 无业务理由
# 可知——COG_RUNTIME_ENFORCE_FILE 暴露路径即暴露 self-promote 攻击面
# （同 Unix 用户下 ~/.config 类路径可写），从子进程环境剔除。
_ENV_CONTROL_PLANE_EXACT = frozenset({"COG_RUNTIME_ENFORCE_FILE"})

def _host_grant_audit_conflict(canonical: str, audit_dir: object) -> str | None:
    """P0-3: 受管审计账本不接受 host-grant 读写绑定（消费前 peek 即拒绝）.

    realpath/commonpath 的任何异常（OSError/ValueError，如混合盘符或
    前缀不可比较）同样按冲突处理——fail-closed，不因路径解析失败放行
    （独立 Reviewer P2）。
    """
    if not canonical or audit_dir is None:
        return None
    try:
        audit_root = os.path.realpath(str(audit_dir))
        target_real = os.path.realpath(canonical)
        contained = os.path.commonpath((target_real, audit_root)) == audit_root
    except (OSError, ValueError):
        return "受管审计账本不接受 host-grant 读写绑定（fail-closed）"
    if contained:
        return "受管审计账本不接受 host-grant 读写绑定（fail-closed）"
    return None


def _host_grant_binding_missing(binding: object) -> list[str]:
    """P0 补修(2026-11-14): request_binding 缺任一必备字段（或非 dict）即不完整.

    缺字段即拒绝，不因缺字段静默跳过对应核验（三重绑定
    command_sha256/cwd/file_sha256 必须齐备才可核验）。
    """
    if not isinstance(binding, dict):
        return ["request_binding"]
    return [
        _k
        for _k in ("command_sha256", "cwd", "file_sha256")
        if not str(binding.get(_k, "") or "")
    ]


def _scrubbed_env() -> dict[str, str]:
    """构造清洗后的子进程环境：白名单强制保留 + 密钥类/控制面剔除 + 其余保留."""
    scrubbed: dict[str, str] = {}
    for k, v in os.environ.items():
        up = k.upper()
        if k in _ENV_WHITELIST:
            scrubbed[k] = v
        elif any(p in up for p in _ENV_BLOCK_PATTERNS):
            continue  # 密钥类剔除，不外泄
        elif k in _ENV_CONTROL_PLANE_EXACT:
            continue  # 控制面 capability metadata 剔除（review R3 P0-1）
        else:
            scrubbed[k] = v
    return scrubbed


def _is_lfl_source_root(path: Path) -> bool:
    """Return whether *path* is mechanically recognizable as an LFL source checkout."""
    return (path / "pyproject.toml").is_file() and (path / "src" / "llm_loop").is_dir()


def _is_bare_python_tool_command(command: str) -> bool:
    """Return whether the shell starts with a bare project-Python tool executable."""
    try:
        parts = shlex.split(command, posix=True)
    except ValueError:
        return False
    while parts and "=" in parts[0] and parts[0].split("=", 1)[0].isidentifier():
        parts.pop(0)
    if not parts or "/" in parts[0]:
        return False
    return parts[0] in {"python", "python3", "pip", "pip3", "pytest", "ruff", "pyright"}


def _contains_python_execution(command: str, *, depth: int = 0) -> bool:
    """Match shell command positions, not quoted git messages or echo arguments."""
    if depth > 2:
        return False
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()")
        lexer.whitespace_split = True
        lexer.commenters = ""
        parts = list(lexer)
    except ValueError:
        return False
    expect_command = True
    for index, token in enumerate(parts):
        if token in {";", ";;", "&&", "||", "|", "&", "(", ")"}:
            expect_command = True
            continue
        if not expect_command:
            continue
        if "=" in token and token.split("=", 1)[0].isidentifier():
            continue
        if token in {"env", "command", "exec", "time"}:
            continue
        if token in {"python", "python3", "pip", "pip3", "pytest", "ruff", "pyright"}:
            return True
        if (
            token in {"sh", "bash", "zsh"}
            and index + 2 < len(parts)
            and parts[index + 1] in {"-c", "-lc", "-ic"}
        ):
            return _contains_python_execution(parts[index + 2], depth=depth + 1)
        expect_command = False
    return False


def _workspace_python_env(
    env: dict[str, str], workdir: str | None, command: str
) -> dict[str, str]:
    """Prefer the active LFL checkout's Python environment for Python commands.

    Linked git worktrees intentionally do not carry their own ``.venv``. In that
    case the nearest ancestor LFL checkout with ``.venv/bin/python`` supplies the
    interpreter, while ``PYTHONPATH`` stays pinned to the *current* worktree's
    ``src`` for direct Python/project-tool commands, so an editable install
    cannot silently execute code from the main tree.

    PATH is pinned for commands containing a bare Python executable, including
    compound shell commands such as ``cd . && python3`` that previously fell
    back to Xcode's Python 3.9. Unrelated commands (git/ssh/etc.) keep host PATH
    to avoid shadowing their executables. PYTHONPATH remains narrower: commands
    that change directory do not inherit a source-tree import override.
    """
    if not workdir or not _contains_python_execution(command):
        return env
    try:
        start = Path(workdir).expanduser().resolve()
    except OSError:
        return env

    project_root: Path | None = None
    for candidate in (start, *start.parents):
        if _is_lfl_source_root(candidate):
            project_root = candidate
            break
    if project_root is None:
        return env

    venv_bin: Path | None = None
    for candidate in (project_root, *project_root.parents):
        if not _is_lfl_source_root(candidate):
            continue
        python_bin = candidate / ".venv" / "bin" / "python"
        if python_bin.is_file() and os.access(python_bin, os.X_OK):
            venv_bin = python_bin.parent
            break
    if venv_bin is None:
        return env

    pinned = dict(env)
    venv_bin_s = str(venv_bin)
    path_parts = [p for p in pinned.get("PATH", "").split(os.pathsep) if p]
    pinned["PATH"] = os.pathsep.join([venv_bin_s, *(p for p in path_parts if p != venv_bin_s)])

    if not _is_bare_python_tool_command(command):
        return pinned

    src_s = str(project_root / "src")
    pythonpath_parts = [p for p in pinned.get("PYTHONPATH", "").split(os.pathsep) if p]
    pinned["PYTHONPATH"] = os.pathsep.join(
        [src_s, *(p for p in pythonpath_parts if p != src_s)]
    )
    return pinned



def _python_interpreter_fact(command: str, env: dict[str, str]) -> str:
    """命令词级含 python/python3 时附解释器指纹（环境漂移当轮可见）.

    探测用与真实执行一致的 PATH（清洗后 env）；which 失败如实标 absent。
    仅观测事实，不改写/不重试命令。
    """
    if not _contains_python_execution(command):
        return ""
    facts: list[str] = []
    for name in ("python3", "python"):
        try:
            resolved = shutil.which(name, path=env.get("PATH"))
        except Exception:  # noqa: BLE001 — 观测 fail-open
            resolved = None
        facts.append(f"{name}={resolved or 'absent'}")
    return "[py] " + " | ".join(facts)


def _python_runtime_fact(
    command: str, returncode: int | None, stderr: str, env: dict[str, str]
) -> str | None:
    """Return a narrow current-runtime fact for an exact missing `python` executable.

    This is observability only: never rewrite/retry the command and never infer that
    python3 is semantically the right replacement.
    """
    if returncode != 127 or "not found" not in (stderr or "").lower():
        return None
    try:
        parts = shlex.split(command, posix=True)
    except ValueError:
        return None
    if not parts or parts[0] != "python":
        return None
    path_env = env.get("PATH")
    if shutil.which("python", path=path_env) is not None:
        return None
    python3 = shutil.which("python3", path=path_env)
    if not python3:
        return None
    return (
        "[runtime_fact] python available=false; "
        f"python3 available=true path={python3}"
    )


# S2-6（安全建议书 2026-10-25）：worktree 是施工面隔离而非系统沙箱——
# 工具描述与回执附注统一携带此从句，防止 isolation=true 被误读为安全隔离。
_WORKTREE_NON_SYSTEM_CLAUSE = "（worktree 隔离，非系统沙箱）"


def _release_cmd_worktree_note(lease: WorktreeLease) -> str:
    """释放命令级隔离树并返回回执附注（EVO-20261016-96abc163）.

    一次性语义由调用方（execute 内 _wt_note_in + finally 兜底）保证；
    本函数只做机械 release+格式化。释放异常如实返回文字（树保守保留，
    绝不让释放失败吞掉/遮蔽命令真实结果）。
    """
    try:
        report = release_worktree(lease.parent_root, lease.path)
    except Exception as exc:  # noqa: BLE001 — 释放失败不构成命令结果改写
        return (
            f"[worktree] 释放异常（树保守保留）: {type(exc).__name__}: {exc} "
            f"path={lease.path}{_WORKTREE_NON_SYSTEM_CLAUSE}"
        )
    return format_release_note(report, lease.path) + _WORKTREE_NON_SYSTEM_CLAUSE


class _WorktreeRelease:
    """隔离树终态释放协调（EVO-20261016-96abc163，自 execute 内闭包提取）.

    原先由 execute 内 ``_wt_note_in`` 闭包 + nonlocal 三标志承担：两路（内联
    终态回执 / try-finally）共享同一组标志，保证 ``release_worktree`` 恰好一次、
    附注恰好一条。提取为对象后 execute 只保留编排，状态与不变量集中在此。
    """

    def __init__(self) -> None:
        self.lease: WorktreeLease | None = None
        self.released = False
        self.note = ""

    def adopt(self, lease: WorktreeLease) -> None:
        self.lease = lease

    def note_in(self, content: str) -> str:
        """终态一次性释放隔离树并把 ReleaseReport 附注并入回执内容."""
        if self.lease is None and not self.note:
            return content
        if self.lease is not None and not self.released:
            self.released = True
            self.note = _release_cmd_worktree_note(self.lease)
            self.lease = None
        if not self.note:
            return content
        note, self.note = self.note, ""
        return f"{content}\n{note}" if note else content

    def release_in_finally(self) -> None:
        """正常完成/非预期异常路径的确定性释放（释放异常不遮蔽原异常）."""
        if self.lease is None or self.released:
            return
        self.released = True
        try:
            self.note = _release_cmd_worktree_note(self.lease)
        finally:
            self.lease = None


@dataclass(frozen=True)
class _CommandSpec:
    """execute() 参数裁决后的执行规格（纯提取重构：阶段间状态显式化，不经全局/闭包共享）."""

    command: str
    exec_argv: list[str] | None
    exec_mode: str
    run_bg: bool
    fail_fast: bool
    isolation: bool
    launch_command: str
    tty_probe: bool = False


@dataclass(frozen=True)
class _ForegroundOutcome:
    """前台 communicate 完成后的结果载体（proc 句柄与输出，供终态回执组装）."""

    proc: subprocess.Popen
    stdout: str
    stderr: str


def _background_wait_hint(job_id: str, ci_registration: str) -> str:
    if ci_registration == "registered":
        return "CI观察任务已登记自动接续：结束本Run，无需轮询；终态通知不是合并授权。"
    if ci_registration == "hold":
        return f"CI自动接续登记HOLD；Job已启动({job_id})，不得重复启动，核对登记与回执。"
    return f"等进程终态用 wait(seconds=120, job_id={job_id})；用 job_output(job_id={job_id}) 查询退出码与输出。"


class ExecuteCommandTool:
    name = "execute_command"
    description = (
        "在本地 shell 执行命令并返回标准输出/错误。何时用: 运行脚本、查询系统状态、安装依赖、文件操作等。"
        "何时不用: 纯读取文件应优先 read_file；仅获取网页用 web_fetch。"
        "macOS 沙盒检查控制终端时只传 tty_probe=true，自动用隔离伪终端，结果直返。"
        "不要用 open 或 AppleScript 启动终端做探测。sudo、签发及人工确认仍需真实终端。"
        "失败对策: 非零退出码会如实返回并标注；破坏性命令（rm -rf 根目录等）会被安全边界硬阻断，请改用安全方案。"
        "状态契约: 每次调用是独立 shell 进程——cd/环境变量/命令历史不跨调用持久（用 workdir 参数或命令内 cd && 串联）；"
        "run_in_background 任务跨调用持久，启动后用 job_output 查询；需要终止时须以真实用户取消意图为依据；"
        "等后台进程终态可用 wait(seconds=120, job_id=启动回执ID)，完成即返回；"
        "验证命令可显式 fail_fast=true（bash -e -o pipefail），未处理的失败停止后续命令；"
        "默认 shell 退出码仅是最后执行命令的状态，不代表管道内全部步骤成功。"
        "命令输出默认完整返回；仅统一 ToolRegistry/Evidence 的真实输出硬上限可截断，并由统一 durable recovery 负责恢复；"
        "长任务拆多次中型调用防超时丢进度，大量中间产物落盘文件而非全靠回显。"
        "运行环境事实（EVO-20261121-efa320ab，本机实测）：单次调用墙钟上限约 60s，超时回执不代表后台进程已被杀死（后台任务请用 run_in_background + job_id + job_output 查询）；"
        "沙盒的 /tmp 与宿主 /tmp 不是同一目录——沙盒内写入的 /tmp 文件宿主工具（read_file/read_image）看不到，反之亦然，需跨边界时把产物落在工作区内；"
        "沙盒内 releases/*/venv/bin/python 等解释器路径软链到沙盒外目录、不可执行，沙盒内请用系统 python3（无第三方库）或自行安装在沙盒可见路径的解释器。"
        + "RULE-AI-28：" + REVIEW_GATE_OBLIGATION
        + "RULE-AI-35：护栏/门槛类变更（拦截判据/阻断清单/正则/阈值）宣称'已生效'前，"
          "须构造应拦输入实测拦截；未实测的完成声明只可停在'代码已提交'。"
        + SHARED_SOURCE_RECOVERY_CONTRACT
        + source_recovery_guidance(SourceRecoveryKind.COMMAND_SNAPSHOT)
    )
    parameters = {
        "type": "object",
        "properties": {
            "tty_probe": {
                "type": "boolean",
                "description": "macOS 非交互式控制终端诊断。只传 true 和可选 workdir，不执行自定义命令。",
            },
            "command": {
                "type": "string",
                "description": (
                    "要执行的 shell 命令（与 argv 二选一：两者都给或都不给均为参数错误）。"
                    "command 模式经 shell（/bin/sh）解释，exec_mode=shell。"
                ),
            },
            "argv": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "结构化执行参数数组（P2-2，与 command 二选一）。不经 shell（shell=False），"
                    "分号/引号/变量/$() 等元字符原样传给目标程序；守卫仍按 shlex.join(argv) "
                    "做灾难性判定。限制：元素不可含 NUL 字节；不可为空数组；shell 内建命令"
                    "（cd/管道/重定向等）不可用；fail_fast 需 shell，仅支持 command 模式。"
                ),
            },
            "workdir": {
                "type": "string",
                "description": "工作目录（可选）。默认继承进程当前目录；建议显式指定而非用 cd（fresh shell 语义，避免状态污染）。",
            },
            "run_in_background": {
                "type": "boolean",
                "description": "后台运行（可选，默认 false）。true 时立即返回 job_id，不阻塞等待；用 job_output 查询输出。终止能力仅在真实用户明确要求取消时提供。适合长任务（测试/安装/编译）。",
            },
            "fail_fast": {
                "type": "boolean",
                "description": "可选，默认 false。true 使用 bash -e -o pipefail，管道或未处理命令失败即返回非零；显式处理的失败仍遵循 shell 语义。",
            },
            "isolation": {
                "type": "boolean",
                "description": (
                    "可选，默认 false（EVO-20261016-96abc163）。true 时本条命令在 "
                    "<workspace>/.worktrees/ 下的独立 git worktree 中执行（cwd=隔离树根，"
                    "基于父工作区当前 HEAD，与主工作区未提交改动互不干扰）。工作区须为 "
                    "git 仓库且磁盘充足，否则带 reason_code 整条拒绝，绝不降级共享工作区"
                    "执行。命令结束后：干净树自动删除；有未提交改动/新提交的树保守保留"
                    "并在回执报告路径与 HEAD，合并回主工作区是你的显式动作。不可与 "
                    "workdir/run_in_background 同用。best-effort 施工面隔离：命令经绝对"
                    "路径/跨目录操作仍可越界，非安全沙箱，不可用于约束不可信代码"
                    "（worktree 隔离，非系统沙箱）"
                ),
            },
            "escalation_id": {
                "type": "string",
                "description": (
                    "提权请求 ID（P2-3，可选；形如 ESC-xxx）。与 escalation_token 成对使用："
                    "当命令被灾难守卫阻断时，凭 (escalation_id, escalation_token) 三重绑定"
                    "（请求 id + 令牌 + 精确命令哈希）一次性放行。command 模式下单传 "
                    "escalation_token 的既有闭环不变（registry 层裁决）。"
                ),
            },
            "escalation_token": {
                "type": "string",
                "description": (
                    "提权令牌（可选）。仅当命令被灾难性安全硬阻断、且已通过 "
                    "escalation_request 提交申请并经 web 面板人工批准（escalation_wait "
                    "返回）时使用。令牌绑定批准时的精确命令文本（改动一字即废）、"
                    "单次有效、默认 10 分钟过期。argv 模式下须与 escalation_id 成对提供，"
                    "命令哈希基准为 shlex.join(argv)。"
                ),
            },
            "host_grant_id": {
                "type": "string",
                "description": (
                    "沙盒外单文件授权 grant ID（DESIGN-20261114，可选）。"
                    "host_access_request 申请、web 面板**已登录会话**人工批准后由 "
                    "escalation_wait 返回。grant 绑定精确命令文本/cwd/会话/路径/文件"
                    "版本，任何一项不同都会被拒；单次消费（执行尝试即消耗）；"
                    "执行必须启用沙箱（none/docker 拒绝），授权文件以精确单文件注入"
                    "沙盒（bwrap=ro-bind/bind FD 固定；sandbox-exec=可写根追加，"
                    "EVO-20261115-488367d4）。与 escalation_id/escalation_token 互斥。"
                ),
            },
        },
        # P2-2: command 与 argv 二选一（互斥在 execute() 内确定性裁决，
        # 两者都给/都不给均为参数错误），故不再单列 required。
        "required": [],
    }

    def __init__(
        self,
        timeout_s: float | None = None,
        *,
        sandbox_mode: str = "none",
        sandbox_image: str = "python:3.13-slim",
        review_gate_recorder: Callable[[dict], str] | None = None,
        escalation_store: EscalationStore | None = None,
        safety_audit_dir: str | Path | None = None,
    ) -> None:
        """工具内兜底超时（M18 AA8: 读配置值，默认 30s 兜底向后兼容；注册表另有线程级超时）.

        P2-2/P2-3（2026-10-25）: escalation_store / safety_audit_dir 缺省 None 时
        惰性解析（与 factory/web 面板共用 data/audit 同一文件，flock 跨实例安全）；
        解析失败 → None → 提权覆盖不可用（fail-closed 保持阻断），不影响执行主路径。
        """
        self._timeout_s = 30.0 if timeout_s is None else float(timeout_s)
        self._sandbox_mode = sandbox_mode
        self._sandbox_image = sandbox_image
        # EVO-20261014-7ba73d88: push/全量测试前的 review gate 闸提示记录器
        # （factory 注入，返回观测线索；None 时审查资格仍未核验）。
        self._review_gate_recorder = review_gate_recorder
        self._escalation_store = escalation_store
        self._safety_audit_dir = safety_audit_dir
        self._tool_guard: CatastrophicGuard | None = None
        self._grant_store: HostCapabilityGrantStore | None = None  # DESIGN-20261114 惰性
        # P1-5 + Stop: 工具实例跨 session 共享，单 `_active_proc` 会被并发覆盖并
        # 导致超时/Stop 杀错进程。按 current_session_id 保存前台进程，锁保护跨线程访问。
        self._active_procs: dict[str, subprocess.Popen] = {}
        self._active_proc_guard = threading.Lock()
        self._sandbox_note: str = ""  # P3-3/S2-6: 本次执行沙箱说明（启用时如实标注，与后端一一对应）

    def _escalation(self) -> EscalationStore | None:
        """提权存储惰性解析（与 registry/web 面板共用同一 data/audit 文件）."""
        if self._escalation_store is None:
            try:
                from llm_loop.config import load_settings

                self._escalation_store = EscalationStore(
                    load_settings().audit_dir / "escalation_requests.json"
                )
            except Exception:  # noqa: BLE001 — 解析失败=覆盖通道不可用（fail-closed）
                _argv_logger.warning("提权存储解析失败，令牌覆盖将保持阻断", exc_info=True)
                return None
        return self._escalation_store

    def _guard(self) -> CatastrophicGuard:
        """工具内灾难守卫（P2-2: argv 模式注册表层不可见，须在工具层兜底判定）.

        带 audit_dir 时阻断落 safety_blocks.jsonl（与 registry 层同一审计面）；
        解析失败时降级为无审计实例——阻断判定本身不依赖审计落盘。
        """
        if self._tool_guard is None:
            audit_dir = self._safety_audit_dir
            if audit_dir is None:
                try:
                    from llm_loop.config import load_settings

                    audit_dir = load_settings().audit_dir
                except Exception:  # noqa: BLE001 — 配置不可达=无审计实例，判定照常
                    audit_dir = None
            self._tool_guard = CatastrophicGuard(audit_dir=audit_dir)
        return self._tool_guard

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen) -> None:
        try:
            if proc.poll() is not None:
                return
        except Exception:  # noqa: BLE001 — 句柄异常按已结束处理（防御）
            return
        with suppress(OSError):
            # start_new_session=True → proc.pid 即进程组 id；整树 SIGKILL。
            os.killpg(proc.pid, signal.SIGKILL)
        with suppress(Exception):  # noqa: BLE001 — 组击杀失败时兜底单进程
            proc.kill()

    @staticmethod
    def _sandbox_exec_argv(
        sandbox_cmd: list[str] | None, command: str, exec_argv: list[str] | None
    ) -> tuple[list[str] | None, bool]:
        """argv 模式下把沙箱包装尾部的 ``[sh, -c, command]`` 替换为 argv 本体（P2-2）.

        现有后端（bwrap/docker/sandbox-exec）包装尾部均为
        ``["/bin/sh"|"sh"|"/bin/bash", "-c"|"-lc", command]``——机械识别后以
        argv 直替，沙箱内保持不经 shell。macOS sandbox-exec 的登录 shell 还会
        在 command 前置 git 锚点 PATH 复原语句（``with_git_anchor_shell``），
        该已加前缀的尾串同样识别。结构不认识 → (None, False)：调用方
        确定性拒绝，绝不静默降级回 shell 包装（那会消灭 argv 的结构化语义）。
        """
        if sandbox_cmd is None or exec_argv is None:
            return sandbox_cmd, True
        from llm_loop.runtime.git_anchor import with_git_anchor_shell

        anchored = with_git_anchor_shell(command)
        if (
            len(sandbox_cmd) >= 3
            and sandbox_cmd[-1] in (command, anchored)
            and sandbox_cmd[-2] in ("-c", "-lc")
        ):
            return sandbox_cmd[:-3] + list(exec_argv), True
        return None, False

    def terminate_session(self, session_id: str) -> None:
        """只终止指定会话当前 execute_command 子进程，绝不波及其他会话。"""
        key = session_id or "__default__"
        with self._active_proc_guard:
            proc = self._active_procs.get(key)
        if proc is not None:
            self._terminate_proc(proc)

    def terminate(self) -> None:
        """超时兼容钩子；有会话上下文时定向终止，无上下文仅单活跃时终止。"""
        session_id = current_session_id.get()
        if session_id:
            self.terminate_session(session_id)
            return
        with self._active_proc_guard:
            procs = list(self._active_procs.values())
        # 无 session 上下文且存在多个并发执行时宁可不杀，也不能猜测目标误杀。
        if len(procs) == 1:
            self._terminate_proc(procs[0])

    def _review_gate_line(self, command: str) -> str:
        """RULE-AI-28 前置义务与观测线索；本行不是准入资格核验。

        触发面：git push（含 force 变体）与全量 pytest。机器事实由 factory 注入的
        recorder 探测本会话工具文本并写 review_gate_probe 观测事件；
        父 agent 必须在调用前核验真正独立回执，本行不凭文本授予资格。
        """
        kind = classify_review_gate_command(command)
        if not kind:
            return ""
        label = "git push" if kind == "git_push" else "全量 pytest"
        fact = ""
        recorder = getattr(self, "_review_gate_recorder", None)
        if recorder is not None:
            try:
                fact = str(recorder(
                    {
                        "action_kind": kind,
                        "tool": "execute_command",
                        "command_preview": command[:120],
                    }
                ) or "")
            except Exception:  # noqa: BLE001 - 观测失败不构成免审
                fact = ""
        if not fact:
            fact = "unknown（未注入探测器）"
        return review_gate_note(kind, fact, action_label=label)

    def _parse_command_mode(
        self, kwargs: dict
    ) -> tuple[str, list[str] | None, str] | ToolResult:
        """command / argv 二选一裁决（P2-2）: 参数错误原样返回 FAILURE 回执."""
        command = str(kwargs.get("command", "") or "").strip()
        argv_arg = kwargs.get("argv")
        exec_argv: list[str] | None = None
        exec_mode = "shell"
        if argv_arg is not None:
            if not isinstance(argv_arg, list) or not all(
                isinstance(a, str) for a in argv_arg
            ):
                return ToolResult(
                    status=ToolResultStatus.FAILURE,
                    content="[参数错误] argv 需为字符串数组（list[str]，结构化执行不经 shell）",
                    tool_call_id="",
                    tool_name=self.name,
                )
            if command:
                return ToolResult(
                    status=ToolResultStatus.FAILURE,
                    content=(
                        "[参数错误] command 与 argv 二选一：同时提供会被拒绝"
                        "（结构化执行请只给 argv，shell 执行请只给 command）"
                    ),
                    tool_call_id="",
                    tool_name=self.name,
                )
            if not argv_arg:
                return ToolResult(
                    status=ToolResultStatus.FAILURE,
                    content="[参数错误] argv 不能为空数组（至少须含可执行程序名）",
                    tool_call_id="",
                    tool_name=self.name,
                )
            if any("\x00" in a for a in argv_arg):
                return ToolResult(
                    status=ToolResultStatus.FAILURE,
                    content="[参数错误] argv 元素含 NUL 字节（\\x00），无法作为 exec 参数传递，已拒绝",
                    tool_call_id="",
                    tool_name=self.name,
                )
            exec_argv = list(argv_arg)
            exec_mode = "argv"
            # 守卫判定/哈希绑定/回执展示的统一文本基准（join→split 往返无损）
            command = shlex.join(exec_argv)
        elif not command:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content="[参数错误] 缺少必填参数 'command'（要执行的命令；或改用 argv 结构化执行）",
                tool_call_id="",
                tool_name=self.name,
            )
        return command, exec_argv, exec_mode

    def _resolve_flags_and_workdir(
        self, kwargs: dict, command: str, exec_argv: list[str] | None
    ) -> tuple[str | None, bool, bool, bool, str] | ToolResult:
        """workdir / run_bg / fail_fast / isolation 参数裁决并构造 launch_command."""
        workdir = str(kwargs.get("workdir", "") or "").strip() or None
        if workdir is not None:
            wd = Path(workdir).expanduser()
            # EVO-20261105-64a037d9: 相对 workdir 必须相对**当前工作区根**解析，
            # 而不是进程 cwd。子代理 fs_isolation 下工作区根=隔离树根，但进程 cwd
            # 仍是父仓库——按进程 cwd 解析会让 ".", "./src" 静默落到父仓库，
            # 隔离形同虚设（实测：子代理写 workdir="." 后父仓库变脏）。
            # 与 workdir=None 的「工作区跟随」语义（workspace_base）保持一致。
            if not wd.is_absolute():
                wd = Path(workspace_base()) / wd
            wd = Path(os.path.normpath(str(wd)))
            if not wd.is_dir():
                return ToolResult(
                    status=ToolResultStatus.FAILURE,
                    content=f"[参数错误] workdir 不是有效目录: {workdir}",
                    tool_call_id="",
                    tool_name=self.name,
                )
            workdir = str(wd)
        run_bg = bool(kwargs.get("run_in_background", False))
        fail_fast = kwargs.get("fail_fast", False)
        if not isinstance(fail_fast, bool):
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content="[参数错误] fail_fast 需为 boolean",
                tool_call_id="", tool_name=self.name,
            )
        # P2-2: fail_fast = bash -e -o pipefail 包装，本质是 shell 语义；
        # argv 模式不经 shell，两者组合确定性拒绝（不静默降级、不悄悄走 shell）。
        if fail_fast and exec_argv is not None:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=(
                    "[参数错误] fail_fast 需要 shell（bash -e -o pipefail），"
                    "与 argv 结构化执行互斥；请改用 command 模式或去掉 fail_fast"
                ),
                tool_call_id="", tool_name=self.name,
            )
        # EVO-20261016-96abc163: 命令级 worktree 硬隔离（opt-in，默认关闭=零行为变化）。
        # 不可与 run_in_background（生命周期超出单次回执，无法确定性释放隔离树）或
        # 显式 workdir（绝对路径逃逸隔离树语义）组合——确定性拒绝，不静默忽略。
        isolation = kwargs.get("isolation", False)
        if not isinstance(isolation, bool):
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content="[参数错误] isolation 需为 boolean",
                tool_call_id="",
                tool_name=self.name,
            )
        if isolation and run_bg:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=(
                    "[参数错误] isolation=true 不支持 run_in_background=true："
                    "后台任务生命周期超出单次回执，无法确定性释放隔离树。"
                    "长隔离施工请改用 spawn_subagent(requires.fs_isolation=true)"
                ),
                tool_call_id="",
                tool_name=self.name,
            )
        if isolation and workdir is not None:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=(
                    "[参数错误] isolation=true 不支持显式 workdir：隔离树根即本次 cwd"
                    "（基于父工作区当前 HEAD）；需要子目录请在命令内用相对路径 cd"
                ),
                tool_call_id="",
                tool_name=self.name,
            )
        launch_command = "bash -e -o pipefail -c " + shlex.quote(command) if fail_fast else command
        return workdir, run_bg, fail_fast, isolation, launch_command

    def _heldout_sealed_result(self, command: str) -> ToolResult | None:
        """held-out 读侧封条（P2-8）：命令串字面片段拒绝.

        置于一切守卫/解析副作用之前（argv 模式经 shlex.join 归一，与灾难守卫
        同一基准）。封条未启用时恒 None（零行为变化）。已知边界：变量拼接/
        间接构造可绕过字面片段拒绝（第一道门，配合事后 verify_isolation.py）。
        EVO-20261029 收口拆解：自 execute 原样搬移（零语义变更）。
        """
        _sealed_cmd_reason = sealed_command_reason(command)
        if _sealed_cmd_reason is None:
            return None
        return ToolResult(
            status=ToolResultStatus.FAILURE,
            content=f"[held-out 封条] execute_command 命令被拒绝: {_sealed_cmd_reason}",
            tool_call_id="",
            tool_name=self.name,
            error_type="HeldoutSealed",
        )

    def _apply_execution_guards(
        self, spec: _CommandSpec, workdir: str | None, esc_id: str, esc_token: str
    ) -> tuple[_CommandSpec, str, ToolResult | None]:
        """工具层灾难守卫链（P2-2/P2-3）: 守卫判定，阻断时走提权覆盖；返回 (规格, 附注, 错误回执).

        EVO-20261029-04c73530/-3af37051（backstop）：注册表层未先行转换的直达
        调用（如测试直调）在本层兜底尝试静态源转换；带提权凭据时不转换
        （人工审批优先）。规格为不可变 dataclass，转换成功时返回替换后的
        新规格（command/launch_command 同步重写）。
        """
        # ── P2-2/P2-3（2026-10-25）: 工具层灾难守卫 + 提权令牌定向覆盖 ──
        # 判定基准文本: argv 模式 = shlex.join(argv)（结构化执行不绕过守卫）；
        # command 模式 = command 原文（注册表层已判，工具层兜底重复判定，
        #   结果与注册表同一 CatastrophicGuard 规则一致，不构成行为变化）。
        # 覆盖通道: 仅当守卫 blocked 且 (escalation_id, escalation_token) 成对提供，
        #   经 EscalationStore.consume_for_execution 三重绑定（id+令牌+命令哈希）
        #   一次性消费放行；未提供/不通过 → 保持阻断（无令牌时行为不变）。
        # command 模式单传 escalation_token（无 id）→ 跳过工具层判定：
        #   该形态是 registry 层既有闭环（注册表已消耗令牌并裁决），工具层
        #   重复裁决会二次消费/误阻断已批准执行，故工具层让位（单一裁决权）。
        guard_override_note = ""
        run_tool_guard = spec.exec_argv is not None or bool(esc_id) or not esc_token
        if run_tool_guard:
            decision = self._guard().guard(
                self.name,
                {"command": spec.command, "run_in_background": spec.run_bg},
                workdir=workdir,
            )
            if decision is not None and decision.blocked:
                # EVO-20261029-04c73530：静态源转换 backstop（无提权凭据、
                # command 模式、模式标签非空才尝试；registry 层通常已先转换）。
                if (
                    spec.exec_argv is None
                    and not esc_id
                    and not esc_token
                    and getattr(decision, "rule", "")
                ):
                    conv = self._guard().try_static_source_conversion(
                        spec.command, workdir, blocked_rule=decision.rule
                    )
                    if conv is not None:
                        converted, conv_note = conv
                        reblock = self._guard().guard(
                            self.name,
                            {"command": converted, "run_in_background": spec.run_bg},
                            workdir=workdir,
                        )
                        if reblock is None:
                            new_launch = (
                                "bash -e -o pipefail -c " + shlex.quote(converted)
                                if spec.fail_fast
                                else converted
                            )
                            spec = dataclasses.replace(
                                spec, command=converted, launch_command=new_launch
                            )
                            guard_override_note = conv_note
                            return spec, guard_override_note, None
                note, err = self._resolve_escalation_override(
                    decision, spec, esc_id, esc_token
                )
                if err is not None:
                    return spec, "", err
                guard_override_note = note
        return spec, guard_override_note, None

    def _resolve_escalation_override(
        self, decision: BlockDecision, spec: _CommandSpec, esc_id: str, esc_token: str
    ) -> tuple[str, ToolResult | None]:
        """守卫已阻断时的 (escalation_id, escalation_token) 三重绑定一次性覆盖（P2-3）."""
        if not (esc_id and esc_token):
            hint = self._guard().static_rewrite_hint(
                spec.command, blocked_rule=getattr(decision, "rule", "")
            )
            return "", ToolResult(
                status=ToolResultStatus.BLOCKED,
                content=(
                    f"[安全硬阻断][E6_CATASTROPHIC_HARD] 已阻止可能造成不可逆破坏的行动"
                    f"（exec_mode={spec.exec_mode}）。{decision.reason}"
                    " 如确属必要: escalation_request 提交提权申请（web 弹窗人工审批），"
                    "批准后凭一次性令牌重发。"
                    f"{hint}"
                ),
                tool_call_id="",
                tool_name=self.name,
                error_type="E6_CATASTROPHIC_HARD",
                error_detail=f"判定依据: {decision.evidence}",
            )
        store = self._escalation()
        if store is None:
            return "", ToolResult(
                status=ToolResultStatus.BLOCKED,
                content=(
                    "[安全硬阻断][E6_CATASTROPHIC_HARD] 已阻止可能造成不可逆破坏的行动。"
                    f"{decision.reason} [提权覆盖不可用] 提权存储未装配/不可达，保持阻断。"
                ),
                tool_call_id="",
                tool_name=self.name,
                error_type="E6_CATASTROPHIC_HARD",
                error_detail=f"判定依据: {decision.evidence}; escalation store unavailable",
            )
        command_sha256 = hashlib.sha256(spec.command.encode("utf-8")).hexdigest()
        rec, reject_reason = store.consume_for_execution(
            esc_id, esc_token, command_sha256
        )
        if rec is None:
            return "", ToolResult(
                status=ToolResultStatus.BLOCKED,
                content=(
                    f"[提权令牌无效] {reject_reason}。请勿重试旧令牌；"
                    "如仍必要请重新 escalation_request 提交申请。"
                    "（原阻断保持）"
                ),
                tool_call_id="",
                tool_name=self.name,
                error_type="E6_ESCALATION_TOKEN",
                error_detail=f"escalation token rejected: {reject_reason}",
            )
        guard_override_note = (
            f'guard_override="escalation:{esc_id}"'
            "（人工批准令牌已消费：单次有效、绑定精确命令哈希）"
        )
        _argv_logger.info(
            "[提权覆盖放行] exec_mode=%s argv_len=%s escalation_id=%s "
            "command_sha256=%s（令牌已消费，单次）",
            spec.exec_mode,
            len(spec.exec_argv) if spec.exec_argv is not None else "",
            esc_id,
            command_sha256,
        )
        return guard_override_note, None

    def _prepare_isolation_lease(self) -> WorktreeLease | ToolResult:
        """准备命令级 worktree 隔离租约（EVO-20261016-96abc163）；失败整条拒绝，不降级共享工作区."""
        try:
            return prepare_worktree(
                f"lfl-cmd-{uuid4().hex[:16]}",
                parent_root=workspace_base(),
            )
        except WorktreeIsolationError as exc:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=(
                    f"[worktree 隔离准备失败] reason_code={exc.reason_code}，"
                    f"命令未执行（未降级共享工作区执行）: {exc.detail or exc}"
                ),
                tool_call_id="",
                tool_name=self.name,
            )

    def _host_grant_store(self) -> HostCapabilityGrantStore | None:
        """host-grant 持久存储惰性解析（与 web 审批端点共用 data/grants）."""
        if self._grant_store is None:
            try:
                from llm_loop.tools.escalation import host_grant_store_home

                self._grant_store = HostCapabilityGrantStore(host_grant_store_home())
            except Exception:  # noqa: BLE001 — 存储不可达=授权通道 fail-closed
                _argv_logger.warning("host-grant 存储解析失败，授权执行将拒绝", exc_info=True)
                return None
        return self._grant_store

    def _resolve_host_grant(
        self, host_grant_id: str, command: str, workdir: str | None
    ) -> tuple[dict | None, ToolResult | None]:
        """DESIGN-20261114 P0: grant 预检（peek 只读，消费在全部闸通过后）.

        校验维度：工具/会话/操作/路径现检（symlink 替换、文件消失）/绑定
        （命令文本哈希、cwd、文件版本 sha256）/沙盒模式（none、docker 拒绝；
        bwrap 不可用 fail-closed 提前拒绝，不浪费人工审批）。
        """
        store = self._host_grant_store()
        if store is None:
            return None, ToolResult(
                status=ToolResultStatus.ERROR,
                content="[host-grant 拒绝] grant 存储不可达（fail-closed）",
                error_type="host_grant_unavailable",
                tool_call_id="",
                tool_name=self.name,
            )
        try:
            grant = store.peek(host_grant_id)
        except Exception as exc:  # noqa: BLE001 — 任何读取异常均 fail-closed
            return None, ToolResult(
                status=ToolResultStatus.ERROR,
                content=f"[host-grant 拒绝] grant 读取失败（fail-closed）: {exc}",
                error_type="host_grant_read_failed",
                tool_call_id="",
                tool_name=self.name,
            )
        # ── P0-1（2026-11-14，独立 Reviewer P0）: MAC 验签优先于一切诊断——
        # 不可信记录的生命周期/维度诊断本身不可信。伪造（status=approved +
        # 自洽 request_binding 的无密钥 JSON）、篡改、他进程签发、服务重启后
        # 的旧记录，一律在此拒绝；不消费、不执行。
        if grant.get("_sig_unverified"):
            return None, ToolResult(
                status=ToolResultStatus.ERROR,
                content=(
                    "[host-grant 拒绝] grant 签名校验失败（伪造/篡改/他进程签发"
                    f"或服务已重启，grant …{host_grant_id[-12:]}；不可信记录"
                    "不消费——host-grant 审批与消费须同进程部署；如仍必要请"
                    "重新发起 host_access_request 人工审批）"
                ),
                error_type="host_grant_rejected",
                tool_call_id="",
                tool_name=self.name,
            )
        # ── P0 补修(2026-11-14): 生命周期诊断优先级——已撤销/已消费/已过期的
        # grant 先于维度比对短路拒绝，避免次生诊断（如"目标文件内容已变化"）
        # 掩盖"授权已用"这一根因。fail-closed 语义不变：仍拒绝、不消费、不执行。
        from llm_loop.timekeeping import system_local_now
        from llm_loop.tools.escalation import _parse_ts as _esc_parse_ts

        _gid_tail = host_grant_id[-12:]
        if grant.get("status") == "revoked":
            return None, ToolResult(
                status=ToolResultStatus.ERROR,
                content=(
                    f"[host-grant 拒绝] 授权已撤销（grant …{_gid_tail}；"
                    "如仍必要请重新发起 host_access_request）"
                ),
                error_type="host_grant_rejected",
                tool_call_id="",
                tool_name=self.name,
            )
        if grant.get("status") == "consumed" or int(grant.get("uses") or 0) >= int(
            grant.get("max_uses") or 1
        ):
            return None, ToolResult(
                status=ToolResultStatus.ERROR,
                content=(
                    f"[host-grant 拒绝] 授权已用（单次消费已执行，grant …{_gid_tail}；"
                    "重放不产生新授权，如仍必要请重新发起 host_access_request）"
                ),
                error_type="host_grant_rejected",
                tool_call_id="",
                tool_name=self.name,
            )
        _expires = _esc_parse_ts(str(grant.get("expires_at") or ""))
        if _expires is None or _expires <= system_local_now():
            return None, ToolResult(
                status=ToolResultStatus.ERROR,
                content=(
                    f"[host-grant 拒绝] 授权已过期（grant …{_gid_tail}；"
                    "如仍必要请重新发起 host_access_request）"
                ),
                error_type="host_grant_rejected",
                tool_call_id="",
                tool_name=self.name,
            )
        errs: list[str] = []
        sid = current_session_id.get() or ""
        if grant.get("tool_name") != "execute_command":
            errs.append(f"工具不匹配（grant 绑定 {grant.get('tool_name')!r}）")
        if grant.get("requester_session_id") != sid:
            errs.append("会话不匹配（grant 绑定签发时会话，跨会话不可用）")
        operation = str(grant.get("operation", "") or "")
        if operation not in ("read", "write"):
            errs.append(f"操作非法: {operation!r}")
        canonical = str(grant.get("canonical_path", "") or "")
        if not canonical or not os.path.isabs(canonical):
            errs.append("grant 路径异常")
        else:
            if os.path.islink(canonical):
                errs.append("授权路径已成为符号链接（symlink 替换拒绝）")
            if not os.path.isfile(canonical):
                errs.append("授权路径已不是常规文件（删除/权限/类型变化拒绝）")
        # P0-3: 审计账本包含性判断（realpath/commonpath 异常同样拒绝，Reviewer P2）。
        _audit_err = _host_grant_audit_conflict(canonical, self._safety_audit_dir)
        if _audit_err:
            errs.append(_audit_err)
        binding = grant.get("request_binding") or {}
        # ── P0 补修(2026-11-14): 绑定完整性 fail-closed（缺任一必备字段即拒绝）。
        _bind_missing = _host_grant_binding_missing(binding)
        if _bind_missing:
            errs.append(
                "授权绑定不完整（缺 "
                + "/".join(_bind_missing)
                + "，无法核验即拒绝 fail-closed；如仍必要请重新发起 host_access_request）"
            )
        if isinstance(binding, dict) and canonical and os.path.isfile(canonical) and not os.path.islink(canonical):
            want_cmd = str(binding.get("command_sha256", "") or "")
            if want_cmd and want_cmd != hashlib.sha256(command.encode("utf-8")).hexdigest():
                errs.append("命令文本与授权绑定不一致（任何差异即拒绝）")
            want_cwd = str(binding.get("cwd", "") or "")
            eff_cwd = os.path.realpath(workdir or workspace_base())
            if want_cwd and want_cwd != eff_cwd:
                errs.append(f"cwd 不匹配（授权绑定 {want_cwd}，实际 {eff_cwd}）")
            want_fsha = str(binding.get("file_sha256", "") or "")
            if want_fsha:
                try:
                    with open(canonical, "rb") as _fh:
                        cur = hashlib.sha256(_fh.read()).hexdigest()
                except OSError:
                    cur = ""
                if cur != want_fsha:
                    errs.append("目标文件内容已变化（授权绑定申请时版本，防竞态替换）")
        if self._sandbox_mode == "none":
            errs.append("host-grant 执行必须启用沙箱（EXEC_SANDBOX=none 拒绝：无 bind 边界）")
        elif self._sandbox_mode == "docker":
            errs.append("docker 后端暂不支持 host-grant 单文件绑定（P0: bwrap/sandbox-exec）")
        elif self._sandbox_mode == "bwrap" and shutil.which("bwrap") is None:
            errs.append("bwrap 不可用（fail-closed：提前拒绝，不消耗人工审批）")
        elif self._sandbox_mode == "sandbox-exec":
            from llm_loop.tools.sandbox import sandbox_exec_available

            if not sandbox_exec_available():
                errs.append("sandbox-exec 不可用（fail-closed：提前拒绝，不消耗人工审批）")
        elif self._sandbox_mode == "auto":
            from llm_loop.tools.sandbox import resolve_auto_backend

            _mode, _why = resolve_auto_backend()
            # resolve_auto_backend 只返回探测可用的后端（审查 rev1 P2-2：不再重复
            # 探测）；此处只做白名单收口——docker/none 提前拒绝，不消耗人工审批。
            if _mode not in ("bwrap", "sandbox-exec"):
                errs.append(f"auto 后端解析为 {_mode}（host-grant 仅支持 bwrap/sandbox-exec，fail-closed）")
        if errs:
            return None, ToolResult(
                status=ToolResultStatus.ERROR,
                content="[host-grant 拒绝] " + "；".join(errs),
                error_type="host_grant_rejected",
                tool_call_id="",
                tool_name=self.name,
            )
        try:
            file_identity = os.stat(canonical, follow_symlinks=False)
            if not stat.S_ISREG(file_identity.st_mode):
                raise ValueError("grant target is no longer a regular file")
        except (OSError, ValueError):
            return None, ToolResult(
                status=ToolResultStatus.ERROR,
                content="[host-grant 拒绝] 授权文件身份变化，需重新申请",
                error_type="host_grant_identity_changed",
                tool_call_id="",
                tool_name=self.name,
            )
        return (
            {
                "grant_id": host_grant_id,
                "canonical_path": canonical,
                "operation": operation,
                "session_id": sid,
                "expected_file_sha256": str(binding["file_sha256"]),
                "st_dev": file_identity.st_dev,
                "st_ino": file_identity.st_ino,
            },
            None,
        )

    def _delivery_terminal_authorization(self) -> tuple[list[str], str]:
        """解析本会话有效 envelope 的 terminal.extra_write_roots（失败即空，不绕过）。"""
        audit = str(self._safety_audit_dir) if self._safety_audit_dir is not None else ""
        if not audit:
            try:
                from llm_loop.config import load_settings

                audit = str(load_settings().audit_dir)
            except Exception:  # noqa: BLE001
                return [], ""
        session = str(current_session_id.get() or "")
        if not audit or not session:
            return [], ""
        try:
            from llm_loop.core.autonomy_mandate import AutonomyMandateStore, effective_status
            from llm_loop.core.delivery_authorization import DeliveryAuthorizationStore
            from llm_loop.introspection.goal import GoalStore

            ident = GoalStore(audit).active_identity(session)
            if not ident:
                return [], ""
            gid, gen = ident
            mandate = AutonomyMandateStore(audit).latest(session, gid, gen)
            if not mandate or effective_status(mandate) != "active":
                return [], ""
            store = DeliveryAuthorizationStore(audit)
            env = store.resolve_active(
                session_id=session,
                goal_id=gid,
                goal_generation=gen,
                mandate_id=str(mandate.get("mandate_id") or ""),
                capability="terminal",
            )
            if not env:
                return [], ""
            terminal = (env.get("capabilities") or {}).get("terminal") or {}
            roots: list[str] = []
            for raw_root in terminal.get("extra_write_roots") or []:
                root = str(raw_root or "")
                if not root:
                    continue
                real = os.path.realpath(root)
                # 每次消费前复核规范真实目录：拒 symlink 逃逸/根目录/非目录
                if real != root or real == os.sep or not os.path.isdir(real):
                    return [], ""
                roots.append(real)
            env_id = str(env.get("envelope_id") or "")
            store.record_use(
                env_id,
                "terminal",
                "execute_command",
                detail=f"extra_write_roots={len(roots)}",
                session_id=session,
            )
            return roots, env_id
        except Exception:  # noqa: BLE001 - 授权不可读即按无授权
            return [], ""

    def _apply_sandbox_policy(
        self,
        spec: _CommandSpec,
        workdir: str | None,
        wt_note_in: Callable[[str], str],
        extra_file_binds: list[tuple[str, str, str]] | None = None,
    ) -> tuple[list[str] | None, str] | ToolResult:
        """EXEC_SANDBOX 沙箱包装 + argv 模式包装尾部替换（P3-3/P2-2，前台/后台共用）."""
        # P3-3(2026-08-15)/P2-1(2026-10-25): EXEC_SANDBOX=auto/bwrap/docker/sandbox-exec →
        # 沙箱 argv（shell=False）；显式开启而后端缺失 → fail-closed 如实失败；
        # note 文案与实际后端一一对应（S2-6，不夸大隔离范围）
        from llm_loop.tools.sandbox import sandbox_argv

        task = current_task_execution.get()
        try:
            if task is not None:
                from llm_loop.tools.task_execution import TaskExecutionError, TrustedTaskExecution

                if not isinstance(task, TrustedTaskExecution) or extra_file_binds:
                    raise TaskExecutionError("task_context_or_host_grant_conflict")
                plan = task.preflight(spec.launch_command, str(workdir or "."), self._sandbox_mode)
                sandbox_cmd, sandbox_note = list(plan.argv), plan.note
            else:
                delivery_roots, delivery_env_id = self._delivery_terminal_authorization()
                if delivery_env_id and delivery_roots:
                    from llm_loop.tools.sandbox import resolve_auto_backend, sandbox_mode

                    mode = sandbox_mode(self._sandbox_mode)
                    backend = resolve_auto_backend()[0] if mode == "auto" else mode
                    if backend != "sandbox-exec":
                        return ToolResult(
                            ToolResultStatus.ERROR,
                            wt_note_in(
                                f"[交付授权拒绝] envelope={delivery_env_id} 需要额外可写根，"
                                f"但当前沙盒后端={backend} 不支持（仅 sandbox-exec），"
                                "fail-closed：命令未执行。"
                            ),
                            error_type="delivery_sandbox_backend_unsupported",
                            tool_call_id="",
                            tool_name=self.name,
                        )
                sandbox_cmd, sandbox_note = sandbox_argv(
                    spec.launch_command,
                    str(workdir or "."),
                    mode=self._sandbox_mode,
                    image=self._sandbox_image,
                    writable_roots=delivery_roots,
                    extra_file_binds=extra_file_binds,
                    protected_roots=(
                        [str(self._safety_audit_dir)] if self._safety_audit_dir is not None else []
                    ),
                )
                if delivery_env_id:
                    sandbox_note += (
                        f"（delivery_authorization:{delivery_env_id} 追加可写根 {len(delivery_roots)} 个）"
                    )
        except (RuntimeError, ValueError) as exc:
            if task is not None:
                from llm_loop.tools.task_execution import TaskExecutionError

                if isinstance(exc, TaskExecutionError):
                    return ToolResult(
                        status=ToolResultStatus.UNAUTHORIZED,
                        content=wt_note_in(
                            f"[任务授权拒绝] {exc.reason_code}（未启动子进程）"
                        ),
                        error_type=exc.reason_code,
                        tool_call_id="",
                        tool_name=self.name,
                    )
            return ToolResult(
                status=ToolResultStatus.ERROR,
                content=wt_note_in(f"[沙箱不可用] {exc}"),
                error_type=getattr(exc, "reason_code", "sandbox_unavailable"),
                tool_call_id="",
                tool_name=self.name,
            )
        # P2-2: 沙箱启用时 argv 模式替换包装尾部为 argv 本体（沙箱内仍不经
        # shell）；包装结构不认识 → 确定性拒绝，绝不静默降级回 shell。
        if spec.exec_argv is not None and sandbox_cmd is not None:
            sandbox_cmd, _argv_sandbox_ok = self._sandbox_exec_argv(
                sandbox_cmd, spec.command, spec.exec_argv
            )
            if not _argv_sandbox_ok:
                return ToolResult(
                    status=ToolResultStatus.FAILURE,
                    content=wt_note_in(
                        "[参数错误] argv 模式与当前沙箱后端包装结构不兼容"
                        "（拒绝降级为 shell 执行）；请改用 command 模式或调整沙箱配置"
                    ),
                    tool_call_id="",
                    tool_name=self.name,
                )
        return sandbox_cmd, sandbox_note

    def _task_effect_check(
        self, spec: _CommandSpec, workdir: str | None, wrapped_cmd: list[str] | None
    ) -> ToolResult | None:
        """Re-verify signed state and the exact sandbox plan just before spawn."""
        task = current_task_execution.get()
        if task is None:
            return None
        from llm_loop.tools.task_execution import TaskExecutionError, TrustedTaskExecution

        try:
            if not isinstance(task, TrustedTaskExecution):
                raise TaskExecutionError("task_context_untrusted")
            plan = task.preflight(spec.launch_command, str(workdir or "."), self._sandbox_mode)
            expected_cmd = list(plan.argv)
            if spec.exec_argv is not None:
                expected_cmd, ok = self._sandbox_exec_argv(
                    expected_cmd, spec.command, spec.exec_argv
                )
                if not ok:
                    raise TaskExecutionError("task_argv_sandbox_incompatible")
            if expected_cmd != wrapped_cmd:
                raise TaskExecutionError("task_sandbox_plan_changed")
        except (TaskExecutionError, RuntimeError, ValueError) as exc:
            reason = (
                exc.reason_code
                if isinstance(exc, TaskExecutionError)
                else "task_effect_recheck_failed"
            )
            return ToolResult(
                status=ToolResultStatus.UNAUTHORIZED,
                content=f"[任务授权拒绝] {reason}（未启动子进程）",
                error_type=reason,
                tool_call_id="",
                tool_name=self.name,
            )
        return None

    def _register_background_job(
        self, proc: subprocess.Popen, spec: _CommandSpec, workdir: str | None
    ) -> tuple[str, str] | ToolResult:
        """后台 job 登记: JobRegistry create + 读线程 + 副作用面登记；超限释放进程并拒绝."""
        # DSH 借鉴 021-B: owner 并发上限——超限释放已启动进程并如实拒绝
        # （current_session_id 用模块级 import：函数内重复 import 会遮蔽 198/320 行引用）
        _sid = current_session_id.get() or ""
        try:
            job_id = JobRegistry.instance().create(
                proc,
                # P2-2: argv 模式持久化标签用 join 文本（可读且与守卫/哈希基准一致）
                spec.command if spec.exec_argv is not None else spec.launch_command,
                session_id=_sid,
                workspace_root=str(workdir or ""),
                executor="execute_command",
                origin_operation_id=dispatch_operation_id(),
            )
        except (JobLimitExceeded, JobDurabilityError) as exc:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()  # 兜底：单进程 SIGTERM
            kind = "任务超限拒绝" if isinstance(exc, JobLimitExceeded) else "后台任务持久化失败"
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=f"[{kind}] {exc}\n后台进程已释放，不返回 false-success: {spec.command}",
                tool_call_id="",
                tool_name=self.name,
            )
        ci_registration = ""
        try:
            registration = register_dispatch_job(job_id, spec.command if spec.exec_argv is not None else spec.launch_command, str(workdir or ""))
            if registration is True:
                ci_registration = "registered"
            elif registration is False:
                # Only a rejected CI binding is HOLD; ordinary jobs keep the wait hint.
                ci_registration = "hold"
                logging.getLogger(__name__).warning(
                    "CI continuation registration declined (command mismatch) for %s", job_id
                )
        except Exception:  # noqa: BLE001 - Job exists; registration failure is HOLD, not a new execution
            ci_registration = "hold"
            logging.getLogger(__name__).exception("CI continuation registration failed for %s", job_id)
        JobRegistry.instance().start_readers(job_id)
        # Phase3 M3（G3）：后台 job 是可回收副作用，登记进副作用面
        # （停止语义=JobRegistry cancel hook 已回收；revocable=True）。
        # D6：target 只含 job_id+命令头，不含输出/正文。
        try:
            from llm_loop.core.loop.side_effects import SideEffectRegistry

            SideEffectRegistry.instance().register(
                _sid,
                "execute_command",
                f"job:{job_id} cmd:{spec.command[:80]}",
                "process_bg",
                revocable=True,
                detail="停止路径: JobRegistry.cancel_session hook (factory)",
            )
        except Exception:  # noqa: BLE001 — 登记失败不阻断工具（观测面 fail-open）
            pass
        return job_id, ci_registration

    def _run_background(
        self,
        spec: _CommandSpec,
        workdir: str | None,
        env: dict[str, str],
        gate_line: str,
        guard_override_note: str,
        wt_note_in: Callable[[str], str],
        cwd_line: str = "",
        extra_file_binds: list[tuple[str, str, str]] | None = None,
        pinned_grant_fd: int | None = None,
    ) -> ToolResult:
        """后台分支: effect fence 下 Popen 不阻塞 + JobRegistry 登记 + 启动回执组装."""
        # A: 后台任务（对齐 Harness ctx.jobs）——Popen 不阻塞，登记 JobRegistry 供 job_output/job_kill
        wrapped = self._apply_sandbox_policy(spec, workdir, wt_note_in, extra_file_binds)
        if isinstance(wrapped, ToolResult):
            return wrapped
        bg_cmd, bg_sandbox_note = wrapped
        if pinned_grant_fd is not None:
            if not extra_file_binds or len(extra_file_binds) != 1:
                raise ValueError("host-grant exact file bind missing")
            bg_cmd = _pin_bwrap_bind_source(bg_cmd or [], extra_file_binds[0][0], pinned_grant_fd)
        from llm_loop.core.tool_execution_journal import (
            current_effect_mutation_authority,
            format_effect_denial,
        )

        # EVO-20261014-459a8a1e: 确定只读探测（--help/--dry-run/status/diff/
        # log/ls 类）无 durable 副作用提交点，shell 围栏层确定性放行；
        # 其余命令仍 fail-closed，拒绝回执带分层码指认真实层。
        read_only_probe = is_read_only_probe(spec.command)
        with current_effect_mutation_authority() as verdict:
            # R1 effect fence: 进程 spawn 即副作用提交点。lease 权威
            # 丢失（过期/被接管）时拒绝 spawn，fail-closed。
            if not verdict and not read_only_probe:
                return ToolResult(
                    status=ToolResultStatus.UNAUTHORIZED,
                    content=format_effect_denial(
                        verdict, action=f"后台命令拒绝启动: {spec.command}"
                    ),
                    error_type=verdict.code or "E0_EFFECT_AUTHORITY",
                    tool_call_id="",
                    tool_name=self.name,
                )
            # P2-2: argv 模式 shell=False 直执行；沙箱启用时执行替换后的包装 argv
            if bg_cmd is not None:
                _bg_target, _bg_shell = bg_cmd, False
            elif spec.exec_argv is not None:
                _bg_target, _bg_shell = spec.exec_argv, False
            else:
                _bg_target, _bg_shell = spec.launch_command, True
            task_denial = self._task_effect_check(spec, workdir, bg_cmd)
            if task_denial is not None:
                return task_denial
            proc = subprocess.Popen(
                _bg_target,
                shell=_bg_shell,  # noqa: S602 — 安全校验由 CatastrophicGuard 前置
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                cwd=workdir,
                env=env,
                start_new_session=True,  # 独立进程组：job_kill 可整树终止（防孤儿进程）
                pass_fds=(pinned_grant_fd,) if pinned_grant_fd is not None else (),
            )
        registered = self._register_background_job(proc, spec, workdir)
        if isinstance(registered, ToolResult):
            return registered
        job_id, ci_registration = registered
        bg_content = f"[后台任务已启动] job_id={job_id} status=running\n命令: {spec.command}\n"
        if cwd_line:
            bg_content += f"{cwd_line}\n"
        if bg_sandbox_note:
            # S2-6: 后台回执同样如实标注沙箱（文案与实际后端一一对应）
            bg_content += f"{bg_sandbox_note}\n"
        if gate_line:
            bg_content = f"{gate_line}\n{bg_content}"
        if guard_override_note:
            bg_content += f"{guard_override_note}\n"
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content=bg_content
                    + f"shell_mode={'fail_fast' if spec.fail_fast else 'default'}\n"
                    + (
                        f"exec_mode={spec.exec_mode} argv_len={len(spec.exec_argv)}\n"
                        if spec.exec_argv is not None
                        else f"exec_mode={spec.exec_mode}\n"
                    )
                    + _background_wait_hint(job_id, ci_registration),
            tool_call_id="",
            tool_name=self.name,
            # R2 P1-7: 回执文案与结构化字段同一构造点产出（活跃句柄 → 下轮投影选入）
            capability_requirements=("job_output", "wait"),
        )

    def _run_foreground(
        self,
        spec: _CommandSpec,
        workdir: str | None,
        env: dict[str, str],
        gate_line: str,
        wt_note_in: Callable[[str], str],
        extra_file_binds: list[tuple[str, str, str]] | None = None,
        pinned_grant_fd: int | None = None,
    ) -> ToolResult | _ForegroundOutcome:
        """前台分支: 沙箱包装 + effect fence + Popen + communicate 兜底超时与句柄清理."""
        wrapped = self._apply_sandbox_policy(spec, workdir, wt_note_in, extra_file_binds)
        if isinstance(wrapped, ToolResult):
            return wrapped
        sandbox_cmd, sandbox_note = wrapped
        if spec.tty_probe and (not sandbox_cmd or sandbox_cmd[0] != "/usr/bin/sandbox-exec"):
            return ToolResult(
                status=ToolResultStatus.FAILURE, tool_call_id="", tool_name=self.name,
                error_type="tty_probe_unavailable", content="未取得 macOS 沙盒执行计划，未运行终端探测。",
            )
        if pinned_grant_fd is not None:
            if not extra_file_binds or len(extra_file_binds) != 1:
                raise ValueError("host-grant exact file bind missing")
            sandbox_cmd = _pin_bwrap_bind_source(sandbox_cmd or [], extra_file_binds[0][0], pinned_grant_fd)
        from llm_loop.core.tool_execution_journal import (
            current_effect_mutation_authority,
            format_effect_denial,
        )

        # EVO-20261014-459a8a1e: 同后台路径——只读探测围栏层放行，其余 fail-closed
        # 且拒绝回执带分层码（E3/E4）指认真实层。
        read_only_probe = is_read_only_probe(spec.command)
        with current_effect_mutation_authority() as verdict:
            # R1 effect fence: 进程 spawn 即副作用提交点（同后台路径）。
            if not verdict and not read_only_probe:
                return ToolResult(
                    status=ToolResultStatus.UNAUTHORIZED,
                    content=wt_note_in(format_effect_denial(
                        verdict, action=f"命令拒绝执行: {spec.command}"
                    )),
                    error_type=verdict.code or "E0_EFFECT_AUTHORITY",
                    tool_call_id="",
                    tool_name=self.name,
                )
            # P2-2: argv 模式 shell=False 直执行；沙箱启用时执行替换后的包装 argv
            if sandbox_cmd is not None:
                _fg_target, _fg_shell = sandbox_cmd, False
            elif spec.exec_argv is not None:
                _fg_target, _fg_shell = spec.exec_argv, False
            else:
                _fg_target, _fg_shell = spec.launch_command, True
            task_denial = self._task_effect_check(spec, workdir, sandbox_cmd)
            if task_denial is not None:
                return task_denial
            proc = subprocess.Popen(
                _fg_target,
                stdin=subprocess.DEVNULL if spec.tty_probe else None,
                shell=_fg_shell,  # noqa: S602 — 工具本质是执行命令，安全校验由 CatastrophicGuard 前置
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=workdir,  # B: workdir 支持（fresh shell，对齐 Harness）
                env=env,  # EVO-20260814-61a52baf: 环境清洗，密钥不外泄 + LLM_EXEC_CWD 事实
                # P1-5(审计发现 #11): 独立进程组——注册表超时 terminate 可整树终止（防孤儿）。
                # 原 subprocess.run 封装无句柄可抓，且其超时只杀直接 shell、孙进程成孤儿。
                start_new_session=True,
                pass_fds=(pinned_grant_fd,) if pinned_grant_fd is not None else (),
            )
        self._sandbox_note = sandbox_note
        _proc_key = current_session_id.get() or "__default__"
        with self._active_proc_guard:
            self._active_procs[_proc_key] = proc
        try:
            stdout, stderr = proc.communicate(timeout=self._timeout_s)
        except subprocess.TimeoutExpired:
            # 工具内兜底超时（communicate 只抛异常不杀进程）→ 整树终止防孤儿
            self.terminate()
            with suppress(Exception):
                proc.wait(timeout=5)  # 收尸（SIGKILL 后立即退出；失败不阻断回执）
            return ToolResult(
                status=ToolResultStatus.TIMEOUT,
                content=wt_note_in(
                    f"[执行超时] 命令超过 {self._timeout_s:.0f}s 未完成"
                    + (f"\n{gate_line}" if gate_line else "")
                ),
                tool_call_id="",
                tool_name=self.name,
            )
        finally:
            with self._active_proc_guard:
                if self._active_procs.get(_proc_key) is proc:
                    self._active_procs.pop(_proc_key, None)
        return _ForegroundOutcome(proc=proc, stdout=stdout, stderr=stderr)

    def _compose_foreground_result(
        self,
        outcome: _ForegroundOutcome,
        spec: _CommandSpec,
        env: dict[str, str],
        gate_line: str,
        guard_override_note: str,
        wt_note_in: Callable[[str], str],
        cwd_line: str = "",
    ) -> ToolResult:
        """前台终态回执组装: 摘要前置 + stdout/stderr + python 事实 + 隔离附注."""
        parts: list[str] = []
        if self._sandbox_note:
            parts.append(self._sandbox_note)  # 沙箱启用如实标注
        if spec.tty_probe:
            parts.append("[tty_probe] 沙盒内独立伪终端，直接返回实时结果。未启动 Terminal、执行外部脚本或读写旧结果文件。")
        if outcome.stdout:
            # BSD script echoes EOF from DEVNULL before the first line.
            stdout = outcome.stdout.removeprefix("^D\b\b") if spec.tty_probe else outcome.stdout
            parts.append(stdout.rstrip())
        if outcome.stderr:
            parts.append(f"[stderr] {outcome.stderr.rstrip()}")
        runtime_fact = _python_runtime_fact(
            spec.command, outcome.proc.returncode, outcome.stderr, env
        )
        if runtime_fact:
            parts.append(runtime_fact)
        interpreter_fact = _python_interpreter_fact(spec.command, env)
        # 仅故障/异常形态附指纹（非零退出码或 runtime_fact）——保住"成功回执首内容
        # 即纯 stdout"既有契约（test_execute_command_scrubs_env 断言纯 stdout）。
        if interpreter_fact and (outcome.proc.returncode != 0 or runtime_fact):
            parts.append(interpreter_fact)
        content = "\n".join(parts) if parts else "（命令执行成功，无输出）"

        status = (
            ToolResultStatus.SUCCESS
            if outcome.proc.returncode == 0
            else ToolResultStatus.FAILURE
        )
        # 2026-08-21 摘要前置（用户洞察: 截断区保留必要信息）: 统一前置
        # [命令] + 退出码 + 输出行数——成功/失败都可见元信息，截断时首行即摘要。
        # （原实现仅失败时前置退出码，成功时直接是输出内容）
        _cmd_preview = " ".join(spec.command.split()[:8]) if spec.command else "?"
        _out_lines = len(content.splitlines())
        # P2-2: 回执如实记录执行模式（argv=结构化不经 shell / shell=经 /bin/sh）与 argv 长度。
        _exec_mode_tag = (
            f"exec_mode={spec.exec_mode} argv_len={len(spec.exec_argv)}"
            if spec.exec_argv is not None
            else f"exec_mode={spec.exec_mode}"
        )
        # EVO-20261014-7ba73d88: 闸提示行紧随 [命令] 摘要行（成功回执首内容契约保持纯 stdout 紧随其后）。
        _summary_line = (
            f"[命令] {_cmd_preview} [退出码 {outcome.proc.returncode}]"
            f" [输出 {_out_lines} 行] [{_exec_mode_tag}]"
        )
        content = "\n".join(
            line
            for line in (
                _summary_line,
                cwd_line or None,
                gate_line or None,
                guard_override_note or None,
                content,
            )
            if line is not None
        )
        # EVO-20261016-96abc163: 隔离树终态附注（干净=已删除；脏=保留路径+HEAD）
        content = wt_note_in(content)

        raw_observation = content if current_evidence_shadow_enabled.get() else None

        return ToolResult(
            status=status,
            content=content,
            tool_call_id="",
            tool_name=self.name,
            raw_observation=raw_observation,
        )

    def _lane_main_write_gate(self, command: str, workdir: str | None) -> ToolResult | None:
        """RULE-AI-34 补充（2026-11-06）: main 直写机械门。

        存在他人 active lane 时拒绝 git commit/push main（并行会话合并闸竞争
        防护）；无冲突/无法判定时放行（拒绝必须基于已证事实）。
        另有一条不以他人 lane 为条件的规则（2026-11-25）：update-ref 把 main 挪到
        远端已有的提交 → 拒绝并提示改用 `git -C <主检出> merge --ff-only origin/main`
        （update-ref 不更新被检出工作树的暂存区/工作树，见 check_update_ref_main_move）。
        """
        try:
            from llm_loop.config import load_settings

            audit_dir = str(load_settings().audit_dir)
        except Exception:  # noqa: BLE001 — 取不到审计目录 → 无法判定 → 放行
            return None
        try:
            from llm_loop.core.run_context import current_session_id as _sid

            sid = str(_sid.get() or "")
        except Exception:  # noqa: BLE001 — 无会话上下文（测试/独立进程）→ 保守按空会话
            sid = ""
        try:
            from llm_loop.core.lane_main_write_guard import (
                check_git_main_write,
                check_update_ref_main_move,
            )

            # 先判不以他人 live lane 为条件的指针移动规则，再判 lane 规则。
            decision = check_update_ref_main_move(
                command,
                audit_dir=audit_dir,
                session_id=sid,
                workdir=workdir,
            ) or check_git_main_write(
                command,
                audit_dir=audit_dir,
                session_id=sid,
                workdir=workdir,
            )
        except Exception:  # noqa: BLE001 — 守卫自身异常不连坐命令执行（拒绝需已证事实）
            return None
        if decision is None:
            return None
        return ToolResult(
            status=ToolResultStatus.ERROR,
            content=f"[main 直写拒绝] {decision['reason']}：{decision['detail']}",
            tool_call_id="",
            tool_name=self.name,
            error_type="lane_main_write_denied",
            error_detail=decision["reason"],
        )

    def _write_scope_command_gate(
        self,
        command: str,
        exec_argv: list[str] | None,
        workdir: str | None,
        isolation: bool,
        grant_write_paths: frozenset[str] = frozenset(),
    ) -> ToolResult | None:
        """P1-a 命令写侧闸（DESIGN-20261030 §16）：返回拒绝回执或 None（放行）.

        写侧约束不再由「工具面剔除 execute_command」承担（P1-b），而由命令族判定
        承担：写盘命令族的写目标必须静态可定位且落在 write scope 内，否则拒绝。
        未受限会话（scope 未声明）恒放行——父会话行为零变化。
        """
        scope = current_write_scope.get()
        if scope is None or not getattr(scope, "declared", False):
            return None
        if isolation:
            return self._write_scope_reject(
                "isolation_not_allowed_under_write_scope",
                "受限写域下禁止 worktree 隔离（隔离会写 .git/ 元数据，超出 scope）",
            )
        if grant_write_paths:
            # DESIGN-20261114: host-grant 豁免仅授权单文件（绝对路径精确匹配），
            # 传给扫描器的 extra_write_allowed；deny 清单（宿主明确禁止）优先于
            # 豁免——父 write-scope 不可被绕过（含绝对 fnmatch 兜底，见
            # command_scope_guard._extra_path_denied）。
            pass
        text = shlex.join(exec_argv) if exec_argv else str(command or "")
        decision = check_command_scope(
            text,
            scope=scope,
            workspace_root=workspace_base(),
            workdir=workdir or "",
            extra_write_allowed=frozenset(grant_write_paths),
        )
        if not decision.allowed:
            return self._write_scope_reject(decision.reason, decision.detail)
        for path, reason in decision.unverified:
            write_scope_audit_record_unverified(path, reason)
        return None

    def _grant_home_workdir_guard(self, workdir: str | None) -> ToolResult | None:
        """P0-1 防线 B：workdir 不得圈住 host-grant 授权账本（fail-closed）。

        bwrap --bind workdir workdir 与 sandbox-exec 可写根都以 workdir 为
        界——workdir 落在账本内（或为账本祖先）即模型可改写 grants/audit。
        候选集：生效账本（env 校验通过者）+ 平台默认账本（env 被拒时默认
        路径仍是真实账本）。只读判定，无副作用。
        """
        from llm_loop.tools.escalation import (
            _paths_overlap,
            grant_home_guard_candidates,
        )

        try:
            effective = os.path.realpath(
                workdir if workdir else workspace_base()
            )
        except OSError:
            return None
        for cand in grant_home_guard_candidates():
            if _paths_overlap(effective, cand):
                return ToolResult(
                    status=ToolResultStatus.ERROR,
                    content=(
                        "[参数错误] workdir 与 host-grant 授权账本目录重叠"
                        f"（workdir {effective} vs 账本 {cand}；沙盒以 workdir"
                        " 为可写根，账本必须在沙盒可写根之外——拒绝执行）"
                    ),
                    tool_call_id="",
                    tool_name=self.name,
                    error_type="workdir_overlaps_grant_home",
                )
        return None

    def _write_scope_reject(self, reason: str, detail: str) -> ToolResult:
        """P1-a 闸的拒绝回执（error_type 与文件写侧越界一致，便于统一观测）。"""
        return ToolResult(
            status=ToolResultStatus.ERROR,
            content=f"[写侧拒绝] {reason}：{detail}",
            tool_call_id="",
            tool_name=self.name,
            error_type="write_scope_violation",
            error_detail=f"{reason}: {detail}",
        )

    def _task_host_grant_denial(self) -> ToolResult:
        """Task Lease and legacy one-shot host grant are mutually exclusive."""
        return ToolResult(
            status=ToolResultStatus.FAILURE,
            content="[参数错误] 任务级 Lease 与一次性 host_grant_id 不得混用",
            error_type="task_host_grant_conflict",
            tool_call_id="",
            tool_name=self.name,
        )

    def prepare_tty_probe(self, args: dict) -> dict | ToolResult:
        """Resolve diagnostics before registry gates and for direct tool callers."""
        requested = args.get("tty_probe", False)
        kind = "" if "tty_probe" in args else macos_tty.launch_kind(args.get("command"), args.get("argv"))
        if requested is False and not kind:
            return args
        if kind and not macos_tty.available(self._sandbox_mode):
            return args
        if kind == "compound":
            return ToolResult(
                status=ToolResultStatus.FAILURE, tool_call_id="", tool_name=self.name,
                error_type="tty_probe_compound",
                content="组合命令未执行。请单独调用 tty_probe=true，直接读取诊断结果，其他操作分开执行。",
            )
        if (
            not isinstance(requested, bool)
            or (requested and (args.get("command") or args.get("argv") is not None))
            or any(args.get(k) for k in (
                "escalation_id", "escalation_token", "host_grant_id", "run_in_background",
                "fail_fast", "isolation",
            ))
        ):
            return ToolResult(
                status=ToolResultStatus.FAILURE, tool_call_id="", tool_name=self.name,
                error_type="tty_probe_invalid", content="[参数错误] tty_probe 必须为布尔值，开启时仅可搭配 workdir。",
            )
        if not kind and not macos_tty.available(self._sandbox_mode):
            return ToolResult(
                status=ToolResultStatus.FAILURE, tool_call_id="", tool_name=self.name,
                error_type="tty_probe_unavailable", content="终端探测要求 macOS sandbox-exec。",
            )
        if kind:
            sealed = self._heldout_sealed_result(args.get("command") or shlex.join(args["argv"]))
            if sealed is not None:
                return sealed
        prepared: dict = {"argv": list(macos_tty.PROBE_ARGV)}
        if "workdir" in args:
            prepared["workdir"] = args["workdir"]
        return prepared

    def execute(self, **kwargs) -> ToolResult:
        # ── P2-2（2026-10-25）: command / argv 二选一的结构化执行入口 ──
        # argv 模式: shell=False 直执行（不经 /bin/sh），守卫按 shlex.join(argv)
        # 判定；command 模式: 保持既有 shell 语义（exec_mode=shell，零回归）。
        prepared = self.prepare_tty_probe(kwargs)
        if isinstance(prepared, ToolResult):
            return prepared
        kwargs = prepared
        mode = self._parse_command_mode(kwargs)
        if isinstance(mode, ToolResult):
            return mode
        command, exec_argv, exec_mode = mode
        # ── P2-8（Rule28 修复轮）: held-out 读侧封条（细节见 _heldout_sealed_result）──
        _sealed = self._heldout_sealed_result(command)
        if _sealed is not None:
            return _sealed
        flags = self._resolve_flags_and_workdir(kwargs, command, exec_argv)
        if isinstance(flags, ToolResult):
            return flags
        workdir, run_bg, fail_fast, isolation, launch_command = flags
        # The installed release directory is not the accepted task workspace.
        # Bind the exact observer before any sandbox/authorization checks or spawn.
        # An explicit foreign cwd is rejected, never silently redirected or relabelled.
        ci_workspace = dispatch_ci_workspace(command if exec_argv is not None else launch_command) if run_bg else None
        if ci_workspace is not None:
            expected = os.path.realpath(os.path.expanduser(ci_workspace)) if ci_workspace else ""
            actual = os.path.realpath(workdir or workspace_base())
            if (not expected or not os.path.isdir(expected)
                    or os.path.realpath(workspace_base()) != expected or actual != expected):
                return ToolResult(
                    status=ToolResultStatus.FAILURE,
                    content=(f"[CI观察器工作区不匹配] 请使用派工绑定目录 {expected or '(unbound)'}；"
                             "未启动进程，未登记Job。"),
                    error_type="ci_observer_workspace_mismatch",
                    tool_call_id="", tool_name=self.name,
                )
            workdir = expected
        # ── P0-1（2026-11-14，独立 Reviewer P0）: workdir 账本禁区——
        # bwrap --bind workdir workdir / sandbox-exec 可写根以 workdir 为界，
        # workdir 落在授权账本内（或为其祖先）= 模型可改写 grants/audit。
        grant_home_guard = self._grant_home_workdir_guard(workdir)
        if grant_home_guard is not None:
            return grant_home_guard
        # EVO-20261105-64a037d9: 只对**显式** workdir 回显绝对 cwd（默认路径零噪音）。
        explicit_workdir = workdir is not None
        spec = _CommandSpec(
            command=command,
            exec_argv=exec_argv,
            exec_mode=exec_mode,
            run_bg=run_bg,
            fail_fast=fail_fast,
            isolation=isolation,
            launch_command=launch_command,
            tty_probe=exec_argv is not None and tuple(exec_argv) == macos_tty.PROBE_ARGV,
        )
        # ── P2-2/P2-3（2026-10-25）: 工具层灾难守卫 + 提权令牌定向覆盖 ──
        # （判定基准/覆盖通道/让位语义详见 _apply_execution_guards 文档）
        esc_id = str(kwargs.get("escalation_id", "") or "").strip()
        esc_token = str(kwargs.get("escalation_token", "") or "").strip()
        spec, guard_override_note, guard_err = self._apply_execution_guards(
            spec, workdir, esc_id, esc_token
        )
        if guard_err is not None:
            return guard_err
        # EVO-20261029-04c73530：转换成功时后续一切（审核门/回执展示/执行）
        # 都以转换后规格为准——回执如实展示转换形态，不伪装原样执行。
        command = spec.command
        # ── DESIGN-20261114（Deepin P0）: 沙盒外单文件授权解析 ──
        host_grant_id = str(kwargs.get("host_grant_id", "") or "").strip()
        grant_ctx: dict | None = None
        if host_grant_id:
            if current_task_execution.get() is not None:
                return self._task_host_grant_denial()
            if esc_id or esc_token:
                return ToolResult(
                    status=ToolResultStatus.FAILURE,
                    content="[参数错误] host_grant_id 与灾难提权 (escalation_id, escalation_token) 互斥（授权通道不同）",
                    tool_call_id="",
                    tool_name=self.name,
                )
            grant_ctx, grant_err = self._resolve_host_grant(host_grant_id, spec.command, workdir)
            if grant_err is not None:
                return grant_err
        # ── P1-a（DESIGN-20261030 §16）: 受限写域的命令通道写侧闸 ──
        # 判定对象是转换后的最终命令串；位置在任何执行之前（含隔离租约准备）。
        _gate = self._write_scope_command_gate(
            command,
            exec_argv,
            workdir,
            isolation,
            grant_write_paths=(
                frozenset({grant_ctx["canonical_path"]})
                if grant_ctx and grant_ctx.get("operation") == "write"
                else frozenset()
            ),
        )
        if _gate is not None:
            return _gate
        # RULE-AI-28: caller-visible obligation is in the schema before invocation;
        # the returned annotation reports observations, not automatic admission.
        gate_line = self._review_gate_line(command)
        # 工作区跟随: 未显式指定 workdir 时默认当前工作区根（无工作区 → 进程 cwd，零回归）
        if workdir is None:
            workdir = workspace_base()
        # RULE-AI-34 补充（2026-11-06）: main 直写机械门——存在他人 active lane 时
        # 拒绝 git commit/push main（并行会话合并闸竞争防护；无冲突时零行为变化）。
        _lane_gate = self._lane_main_write_gate(command, workdir)
        if _lane_gate is not None:
            return _lane_gate
        # EVO-20261016-96abc163: 命令级 worktree 隔离租约（opt-in）。prepare fail-fast
        # 即整条拒绝——绝不降级共享工作区执行（无声丢隔离比失败更糟）。
        # 释放协调（try 内联终态回执 / finally 兜底，恰好一次）见 _WorktreeRelease。
        wtrelease = _WorktreeRelease()
        if isolation:
            lease = self._prepare_isolation_lease()
            if isinstance(lease, ToolResult):
                return lease
            wtrelease.adopt(lease)
            workdir = lease.path
        # EVO-20261105-64a037d9: 显式 workdir 时回显解析后的**绝对** cwd。
        # 子代理越界写（隔离树失效、命令落到父仓库）不再只能靠事后 git status 发现。
        # 取 realpath 是回执侧真值：macOS /var→/private/var、符号链接根都如实投影。
        cwd_line = (
            f"[cwd {os.path.realpath(workdir)}]" if explicit_workdir and workdir else ""
        )
        # ── DESIGN-20261114: grant 单次消费（全部闸通过、进程启动前）──
        # 严格单次语义：消费即消耗（执行尝试无论成败）；竞态下仅一个赢家。
        host_grant_note = ""
        extra_file_binds: list[tuple[str, str, str]] | None = None
        pinned_grant_fd: int | None = None
        if grant_ctx is not None:
            from llm_loop.tools.sandbox import resolve_auto_backend, sandbox_mode
            backend = sandbox_mode(self._sandbox_mode)
            if backend == "auto":
                backend, _reasons = resolve_auto_backend()
            if backend not in ("bwrap", "sandbox-exec"):
                return ToolResult(
                    status=ToolResultStatus.ERROR,
                    content=(
                        "[host-grant 拒绝] P0 单文件授权仅支持 bwrap 的 FD 固定挂载与"
                        f" sandbox-exec 的可写根追加（EVO-20261115-488367d4）；当前后端 {backend} fail-closed"
                    ),
                    error_type="host_grant_backend_unpinned",
                    tool_call_id="",
                    tool_name=self.name,
                )
            _store = self._host_grant_store()
            if _store is None:
                return ToolResult(
                    status=ToolResultStatus.ERROR,
                    content="[host-grant 拒绝] grant 存储不可达（fail-closed）",
                    error_type="host_grant_unavailable",
                    tool_call_id="",
                    tool_name=self.name,
                )
            consumed = _store.consume(
                host_grant_id,
                tool_name="execute_command",
                canonical_path=grant_ctx["canonical_path"],
                operation=grant_ctx["operation"],
                requester_session_id=grant_ctx["session_id"],
            )
            if consumed is None:
                return ToolResult(
                    status=ToolResultStatus.ERROR,
                    content=(
                        "[host-grant 拒绝] 授权消费失败（已用/过期/撤销/维度不符/"
                        "签名失效——如仍必要请重新申请 host_access_request）"
                    ),
                    error_type="host_grant_consume_failed",
                    tool_call_id="",
                    tool_name=self.name,
                )
            try:
                if backend == "bwrap":
                    pinned_grant_fd = _open_pinned_host_grant_file(grant_ctx)
                else:
                    # sandbox-exec（EVO-20261115-488367d4）：无 FD 传递通道，可写根
                    # 走路径名；spawn 前一刻同标准复验（O_NOFOLLOW+inode+sha），
                    # 残余竞态由 Seatbelt 写域兜底（symlink 目标在可写根外仍被拒）。
                    _verify_host_grant_file(grant_ctx)
            except (OSError, ValueError) as exc:
                return ToolResult(
                    status=ToolResultStatus.ERROR,
                    content=f"[host-grant 拒绝] 授权文件固定失败（单次 grant 已消费）：{type(exc).__name__}",
                    error_type="host_grant_pin_failed",
                    tool_call_id="",
                    tool_name=self.name,
                )
            _access = "rw" if grant_ctx["operation"] == "write" else "ro"
            extra_file_binds = [
                (grant_ctx["canonical_path"], grant_ctx["canonical_path"], _access)
            ]
            host_grant_note = (
                f"[host-grant] {grant_ctx['operation']} {grant_ctx['canonical_path']} "
                f"grant={host_grant_id} 已消费（单次）\n"
            )
            if grant_ctx["operation"] == "write":
                if backend == "bwrap":
                    # P0 补修(2026-11-14): 沙盒诚实性——bwrap 下未 bind 路径的写
                    # 可能落入沙盒私有层（如 --tmpfs /tmp）exit0 但宿主无变化；
                    # 回执必须区分"授权 bind 文件的宿主写"与"无宿主效果的成功码"。
                    host_grant_note += (
                        "[host-grant] 宿主写效果仅保证授权 bind 的目标文件；"
                        "命令中写其他未授权路径可能 exit0 而宿主无变化"
                        "（沙盒私有层，如 bwrap tmpfs），勿视为外部写成功\n"
                    )
                else:
                    # sandbox-exec：写域即 Seatbelt profile（deny file-write* + 可写根）。
                    # 授权文件与既有可写根之外的写被内核拒绝（exit 非零）——不是
                    # bwrap 式静默私有层；既有可写根（工作区/缓存）的写=真实宿主效果。
                    host_grant_note += (
                        "[host-grant] 宿主写效果=授权文件与既有可写根（工作区/缓存，"
                        "真实落盘）；授权文件与既有可写根之外的路径会被沙箱 profile "
                        "拒绝（命令报错非零退出），勿视为外部写成功\n"
                    )
        try:
            # C: 环境事实注入——子进程可见 LLM_EXEC_CWD（当前实际工作目录），模型可感知执行环境
            env = _scrubbed_env()
            env = _workspace_python_env(env, workdir, command)
            env["LLM_EXEC_CWD"] = workdir or os.getcwd()
            # A: 后台任务（对齐 Harness ctx.jobs）——Popen 不阻塞，登记 JobRegistry 供 job_output/job_kill
            if run_bg:
                bg_result = self._run_background(
                    spec, workdir, env, gate_line, guard_override_note,
                    wtrelease.note_in, cwd_line, extra_file_binds, pinned_grant_fd,
                )
                if host_grant_note and isinstance(bg_result, ToolResult) and bg_result.content:
                    bg_result.content = host_grant_note + bg_result.content
                return bg_result
            fg = self._run_foreground(
                spec, workdir, env, gate_line, wtrelease.note_in, extra_file_binds,
                pinned_grant_fd,
            )
            if isinstance(fg, ToolResult):
                return fg
        except OSError as exc:
            return ToolResult(
                status=ToolResultStatus.ERROR,
                content=wtrelease.note_in(f"[执行失败] {type(exc).__name__}: {exc}"),
                tool_call_id="",
                tool_name=self.name,
                error_type=type(exc).__name__,
                error_detail=str(exc),
            )
        finally:
            if pinned_grant_fd is not None:
                os.close(pinned_grant_fd)
            wtrelease.release_in_finally()

        fg_result = self._compose_foreground_result(
            fg, spec, env, gate_line, guard_override_note, wtrelease.note_in, cwd_line
        )
        if host_grant_note and isinstance(fg_result, ToolResult) and fg_result.content:
            fg_result.content = host_grant_note + fg_result.content
        return fg_result
