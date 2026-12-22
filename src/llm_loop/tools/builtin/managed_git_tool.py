"""Model-facing managed Git adapter for linked worktrees (DESIGN-20261119 FR-16).

A linked worktree's ``.git`` is a pointer file to a gitdir outside the worktree.
Under the command sandbox (writable root = workdir) git metadata writes fail
with EPERM. Instead of widening the sandbox to ``.git``, the fixed operations
below run in the trusted host process with validated arguments only: no
arbitrary Git argv/options, no hooks, filters, Lease identities or review
gate bypasses are accepted here.
"""

from __future__ import annotations

import json
import os
from typing import Any

from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.core.run_context import (
    current_task_execution,
    current_workspace_root,
    workspace_base,
)
from llm_loop.tools.managed_git import LinkedWorktreeGitAdapter, ManagedGitError

_ALLOWED_KEYS = {
    "fetch": frozenset({"operation", "worktree", "remote"}),
    "merge": frozenset({"operation", "worktree", "target", "ff_only", "message"}),
    "commit": frozenset({"operation", "worktree", "paths", "message"}),
}

_FAILURE_HINTS = {
    "git_merge_conflict": (
        "merge 冲突已留在工作树（MERGE_HEAD 存在）；请先用只读 git status 核对并人工处理，勿重试。"
    ),
    "git_external_filter_denied": (
        "仓库存在 filter 属性，已拒绝以免执行外部 filter 命令；请先核对 .gitattributes/仓库配置。"
    ),
    "git_worktree_outside_workspace": (
        "worktree 必须是当前工作区根、其下目录或当前写域允许的目录。"
    ),
    "git_task_lease_context_denied": (
        "Task Lease 会话的提交走 task_git_commit；merge 不在本工具契约内。"
    ),
}


class ManagedGitTool:
    name = "managed_git"
    description = (
        "受管 Git 适配器（Host 进程执行固定动词 fetch/merge/commit），用于 linked worktree"
        " 的 .git 是指针文件、gitdir 在工作树外而被命令沙箱 EPERM 拒绝的场景；"
        "不允许任意 git argv/选项、hooks、Lease 身份或既有审批门禁绕过。"
        "何时用: 沙箱内 git fetch/merge/commit 报 Operation not permitted 且失败路径在"
        " .git/worktrees/…。何时不用: 普通只读 git（status/diff/log）照常用 execute_command；"
        "远端推送仍走原独立审查门禁；Task Lease 会话提交用 task_git_commit。"
        "worktree 缺省当前工作区根，必须位于当前工作区（或就是它）；"
        "merge 默认 --ff-only，仅 ff_only=false 时可给 message 生成 --no-ff 合并提交。"
    )
    compact_description = (
        "受管 Git 适配器：Host 进程执行固定动词 fetch/merge/commit，用于 linked worktree"
        "的 gitdir 在工作树外被命令沙箱拒写时；worktree 缺省当前工作区根；"
        "不接受任意 git 选项或 Lease 身份（远端推送与 Task Lease 提交仍走原门禁）。"
    )
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["fetch", "merge", "commit"],
                "description": "固定动词：fetch/merge/commit",
            },
            "worktree": {
                "type": "string",
                "description": "linked worktree 根（绝对路径或相对当前工作区）；缺省当前工作区根",
            },
            "remote": {
                "type": "string",
                "description": "fetch 用：仓库已配置的 remote 名（如 origin）",
            },
            "target": {
                "type": "string",
                "description": "merge 用：可解析为 commit 的 ref/sha（不能以 - 开头）",
            },
            "ff_only": {
                "type": "boolean",
                "description": "merge 用：默认 true=--ff-only；false 时需 message，生成 --no-ff 合并提交",
            },
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 64,
                "description": "commit 用：相对该 worktree 的显式文件路径（须为常规文件，属于当前写域）",
            },
            "message": {
                "type": "string",
                "description": "commit 或 merge(ff_only=false) 用：单行提交说明，≤200 字符",
            },
        },
        "required": ["operation"],
        "additionalProperties": False,
    }

    def __init__(self, *, protected_roots: tuple[str, ...] = ()) -> None:
        self._adapter = LinkedWorktreeGitAdapter(protected_roots=protected_roots)

    def _fail(self, reason: str, *, hint: str = "") -> ToolResult:
        content = f"[managed_git HOLD] {reason}。"
        if hint:
            content += f" {hint}"
        content += (
            " 未推送、未发布；若效果不确定，先只读核对 git status/HEAD，不要自动重试。"
        )
        return ToolResult(
            status=ToolResultStatus.FAILURE,
            content=content,
            tool_call_id="",
            tool_name=self.name,
            error_type=reason,
        )

    @staticmethod
    def _resolve_worktree(raw: object) -> str | None:
        if raw is None or raw == "":
            base = current_workspace_root.get() or workspace_base()
            return os.path.realpath(base)
        if not isinstance(raw, str):
            return None
        base = workspace_base()
        path = raw if os.path.isabs(raw) else os.path.join(base, raw)
        return os.path.abspath(path)

    def execute(self, **kwargs: Any) -> ToolResult:
        operation = kwargs.get("operation")
        if operation not in _ALLOWED_KEYS:
            return self._fail("managed_git_operation_invalid")
        if set(kwargs) - _ALLOWED_KEYS[operation]:
            return self._fail("managed_git_arguments_invalid")
        if current_task_execution.get() is not None and operation in ("merge", "commit"):
            return self._fail("git_task_lease_context_denied")
        try:
            worktree = self._resolve_worktree(kwargs.get("worktree"))
            if not worktree:
                return self._fail("managed_git_arguments_invalid")
            if operation == "fetch":
                remote = kwargs.get("remote")
                if not isinstance(remote, str):
                    return self._fail("managed_git_arguments_invalid")
                result = self._adapter.fetch(worktree, remote)
            elif operation == "merge":
                target = kwargs.get("target")
                ff_only = kwargs.get("ff_only", True)
                message = kwargs.get("message")
                if (
                    not isinstance(target, str)
                    or not isinstance(ff_only, bool)
                    or (message not in (None, "") and not isinstance(message, str))
                ):
                    return self._fail("managed_git_arguments_invalid")
                result = self._adapter.merge(
                    worktree, target, ff_only=ff_only, message=message
                )
            else:
                paths = kwargs.get("paths")
                message = kwargs.get("message")
                if not isinstance(paths, list) or not isinstance(message, str):
                    return self._fail("managed_git_arguments_invalid")
                result = self._adapter.commit(worktree, paths, message)
        except ManagedGitError as exc:
            return self._fail(
                exc.reason_code, hint=_FAILURE_HINTS.get(exc.reason_code, "")
            )
        except (OSError, ValueError) as exc:
            return self._fail(f"managed_git_preflight_unavailable:{type(exc).__name__}")
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content="[managed_git] "
            + json.dumps(result, ensure_ascii=False, sort_keys=True),
            tool_call_id="",
            tool_name=self.name,
        )
