"""合并队列（P2a·S0）：main 合入串行化 + 合并建议卡.

设计依据: docs/design/DESIGN-20261105-main-lane-parallel-delivery-v1.md §4.4 / §4.4.1 / §5 / §8-P2a

范围裁定（S0 = human_confirm，三级授权中唯一默认开闸级）:
- 本模块只做「排队 → 串行闸 → 四条机检 → 合并建议卡」，**不执行任何 git merge/push**;
  即使配置 lane_auto_merge=true，attempt_auto_merge 也一律抛 MergeNotSupportedError
  ——S1/S2 执行器属 P2b 未交付，绝不允许调用方误以为"已自动化"。

== 双账本与一致性依据（当前态为何不靠事件重放）==
- merge_queue.jsonl:        当前态，一行一条队列项，last-write-wins + version CAS，**读的唯一权威源**;
- merge_queue_events.jsonl: 只追加事件，仅供审计回放。

一致性依据:
1. 两份文件的每次变更都在同一把 flock 临界区内完成: 先原子重写 state（tmp + os.replace），
   再 append 事件，不存在两文件并发交错的窗口;
2. 事件写失败只告警不回滚 state（与 lane.py / goal.py 同口径）——最坏分歧是
   「state 已推进、审计缺一条」，绝无「事件领先 state」的中间态;
3. state 出现不可解析行一律 fail-closed 抛 MergeQueueCorruptionError，
   绝不从事件回放"猜"当前态（事件不参与正确性判定）。

== 串行化（验收 A4）==
同一时刻全局至多一条队列项处于 merging；只读 preflight 可并行:
- check-and-set（"是否已有 slot 占用" + 改状态）在 flock 内原子完成;
- 持有者落盘 = state 文件里 status = merging 的那条记录
  （含 slot_acquired_at / slot_owner），跨进程可见，不依赖任何进程内内存;
- 第二个请求回执 ok=False + reason_code=merge_slot_busy + holder 详情，其队列项保持 queued 不降级。

== main 前进语义（§5 时序代价的 S0 处置）==
note_main_advanced(new_sha) 只把 **status=queued** 的项标 stale（保留在队列）;
已进入 preflight/merging 的项不动（合并临界区自会二次比对 sha），终态项不动。
绝不静默删除、绝不直接判 failed——stale 项刷新 base 后 requeue + 再次 preflight 可继续。

== slot 生命周期 ==
占用: request_merge 成功；释放: abort（人工）、mark_merged（登记完成）。
preflight 与 ready_for_confirm 不占槽；确认时重新核验当前 main 与预检基线。

== 可一步 revert 性（§4.4.1 机检第 10 条，父代理补充要求）==
S0 阶段 merge commit 尚不存在，无法对真实提交做事后核对，因此建议卡按政策**预判**:
合并临界区规定 --no-ff 且父即当前 main head（§4.4），故 revertible=true +
revert_blocker="predicted_from_no_ff_policy"。P2b 执行器落地后应改为对真实 merge commit
判定 not_no_ff / parent_not_main_head；**不把未知当 false**。
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import stat
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from llm_loop.introspection.lane import _normalize_paths
from llm_loop.introspection.task_claim import overlapping_paths
from llm_loop.timekeeping import system_local_now, system_local_now_iso

logger = logging.getLogger(__name__)

QUEUE_STATUSES = ("queued", "preflight", "ready_for_confirm", "merging", "merged", "failed", "aborted")
QUEUE_TERMINAL_STATUSES = ("merged", "failed", "aborted")
# lane 账本终态（与 goal_coordination._TERMINAL_LANE_STATUSES 同口径；刻意本地
# 定义——goal_coordination 反向依赖本模块，顶层互 import 会新增 runtime 环，
# R9-P2-06a 恒 0 终态：环计数只减不增）。
_LANE_TERMINAL_STATUSES = frozenset({"merged", "closed", "abandoned"})
# 全局串行仅保护实际 merging；只读 preflight 与待确认项不占槽。
SLOT_STATUSES = ("merging",)

# 四条机检的 check 名（run_preflight 逐项返回 {check, verdict, reason_code, evidence}）
CHECK_BASE = "base_main_current"
CHECK_MERGE_TREE = "merge_tree_clean"
CHECK_PATHS = "paths_disjoint"
CHECK_VERIFY = "verify_covers_base"

_TRUTHY = {"1", "true", "yes", "on"}


class MergeQueueCorruptionError(RuntimeError):
    """merge_queue.jsonl 存在损坏记录，当前查询无法安全判定。"""


class MergeQueueVersionConflictError(RuntimeError):
    """expected_version CAS 冲突：在 flock 内检出，写入未发生（与 A9 同款语义）。"""

    def __init__(self, *, lane_id: str, expected: int, current: int) -> None:
        self.lane_id = lane_id
        self.expected = expected
        self.current = current
        super().__init__(f"version_conflict lane={lane_id} expected={expected} current={current}")


class MergeQueueConstraintError(RuntimeError):
    """违反硬约束（重复入队 / 非法迁移 / 缺必填字段 / 终态不可逆）。"""


class MergeQueueProofError(MergeQueueConstraintError):
    """合并结果无法在真实 refs/heads/main 上被证明：fail-closed 拒绝登记。"""

    def __init__(self, proof: dict[str, Any]) -> None:
        self.proof = proof
        self.reason_code = str(proof.get("reason_code") or "merge_not_proven")
        super().__init__(str(proof.get("detail") or "合并结果未在真实 main 上证明"))


class MergeNotSupportedError(RuntimeError):
    """S0 阶段本模块不执行 git merge/push；显式未实现，防止误以为已自动化。"""


@dataclass
class QueueEntry:
    """一条等待合入 main 的队列项（lane 快照 + 队列自身状态）."""

    queue_id: str
    lane_id: str
    branch: str
    head_sha: str
    base_main_sha: str
    paths: list[str] = field(default_factory=list)
    verify_ref: str = ""
    lane_version: int | None = None  # exact Lane snapshot, not queue version
    status: str = "queued"  # queued|preflight|ready_for_confirm|merging|merged|failed|aborted
    stale: bool = False
    stale_reasons: list[str] = field(default_factory=list)
    stale_since_main: str = ""
    last_preflight: dict[str, Any] = field(default_factory=dict)
    failure_reasons: list[str] = field(default_factory=list)
    # 失败分诊（D3：读时纯函数算出，落账只为「首次可查询」；老记录缺字段由 classify_failure 现算）
    failure_class: str = ""
    primary_check: str = ""
    primary_reason: str = ""
    cascade_of: str = ""
    evidence_hint: str = ""
    auto_retry_attempt: int = 0
    next_retry_at: str = ""
    needs_human: bool = False
    close_reason: str = ""
    slot_acquired_at: str = ""
    slot_owner: str = ""  # 显示用，不作鉴权（与 lane 口径一致）
    version: int = 1
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------- 机检（纯函数，供 run_preflight 与建议卡复用） ----------------


_GIT_READ_ONLY = ("rev-parse", "merge-tree", "log", "show", "merge-base")

# 与 lane_gate._run_git_readonly 同一口径：head_sha / base_main_sha 等是模型可控
# 输入（lane_queue_submit 可传），以 "-" 开头的一律拒绝，避免被 git 解析成选项。
_GIT_ALLOWED_FLAGS = frozenset(
    {"--write-tree", "--name-only", "--no-commit-id", "-n", "-z", "--verify", "--is-ancestor"}
)
_GIT_ALLOWED_FLAG_PREFIXES = ("--format=", "--pretty=")


def _git(repo_root: str, *args: str, timeout: int = 15) -> tuple[int, str, str]:
    """只读 git 调用（rev-parse / merge-tree / log / show 白名单内）。失败不抛，回执交调用方判定。"""
    if not repo_root:
        return -1, "", "repo_root 未配置"
    if not args or args[0] not in _GIT_READ_ONLY:
        return -1, "", f"git 子命令超出只读白名单: {list(args)[:1]}"
    for raw in args[1:]:
        arg = str(raw)
        if arg.startswith("-") and not (
            arg in _GIT_ALLOWED_FLAGS
            or any(arg.startswith(prefix) for prefix in _GIT_ALLOWED_FLAG_PREFIXES)
        ):
            return -1, "", f"git 参数含不允许的选项: {arg!r}"
    try:
        proc = subprocess.run(
            ["git", "-C", repo_root, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", f"{type(exc).__name__}: {exc}"
    return proc.returncode, proc.stdout, proc.stderr


def _main_ref_full(main_ref: str) -> str:
    ref = str(main_ref or "main").strip()
    return ref if ref.startswith("refs/") else f"refs/heads/{ref}"


_SHA_FULL_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def _resolve_main_head(repo_root: str, main_ref: str) -> tuple[str, str]:
    """解析真实 main 分支 ref 的 commit；失败返回 ("", detail)。"""
    full_ref = _main_ref_full(main_ref)
    rc, out, err = _git(repo_root, "rev-parse", "--verify", f"{full_ref}^{{commit}}")
    head = out.strip() if rc == 0 else ""
    if head:
        return head, ""
    detail = (err or out or "").strip()[:200] or f"git rev-parse {full_ref} 失败"
    return "", f"无法解析 {full_ref}：{detail}"


def verify_head_on_main(repo_root: str, head_sha: str, *, main_ref: str = "main") -> dict[str, Any]:
    """核验候选提交 head_sha 已在真实 main 分支历史中（FF 或 merge commit 都算）。

    fail-closed：缺仓库、缺 main、缺 SHA 或 git 判定失败都返回 ok=False。
    """
    head = str(head_sha or "").strip().lower()
    out: dict[str, Any] = {
        "ok": False,
        "reason_code": "",
        "detail": "",
        "main_head": "",
        "head_sha": head,
    }
    if not repo_root:
        out["reason_code"] = "repo_root_unavailable"
        out["detail"] = "repo_root 未配置，无法核验 refs/heads/main"
        return out
    main_head, err = _resolve_main_head(repo_root, main_ref)
    if not main_head:
        out["reason_code"] = "main_head_unknown"
        out["detail"] = err
        return out
    out["main_head"] = main_head
    if not _SHA_FULL_RE.fullmatch(head):
        out["reason_code"] = "head_sha_invalid"
        out["detail"] = f"lane 候选 head_sha 缺失或不是完整提交 SHA：{head[:40]!r}"
        return out
    rc, rev_out, rev_err = _git(repo_root, "rev-parse", "--verify", f"{head}^{{commit}}")
    if rc != 0 or not rev_out.strip():
        out["reason_code"] = "head_sha_unknown"
        out["detail"] = f"lane 候选 {head[:12]} 不存在于仓库：{(rev_err or '').strip()[:160]}"
        return out
    rc, _out, err = _git(repo_root, "merge-base", "--is-ancestor", head, main_head)
    if rc == 1:
        full_ref = _main_ref_full(main_ref)
        out["reason_code"] = "merge_not_on_main"
        out["detail"] = (
            f"lane 候选 {head[:12]} 不在 {full_ref}（{main_head[:12]}）的历史中："
            f"可能在 detached HEAD 上执行了 merge（只移动 HEAD，未移动 {full_ref}），"
            "或尚未真正合入 main"
        )
        return out
    if rc != 0:
        out["reason_code"] = "main_probe_failed"
        out["detail"] = f"git merge-base 核验失败（rc={rc}）：{(err or '').strip()[:160]}"
        return out
    out["ok"] = True
    return out


def verify_merge_lands_on_main(
    repo_root: str, *, head_sha: str, merge_commit: str, main_ref: str = "main"
) -> dict[str, Any]:
    """核验调用方自报的 merge_commit 已在真实 main 上，且包含 lane 候选 head_sha。

    fail-closed：缺 merge_commit / 非法 SHA / 不在 main / 不包含候选 → ok=False。
    """
    merged = str(merge_commit or "").strip().lower()
    out: dict[str, Any] = {
        "ok": False,
        "reason_code": "",
        "detail": "",
        "main_head": "",
        "merge_commit": merged,
        "head_sha": str(head_sha or "").strip().lower(),
    }
    if not repo_root:
        out["reason_code"] = "repo_root_unavailable"
        out["detail"] = "repo_root 未配置，无法核验 refs/heads/main"
        return out
    main_head, err = _resolve_main_head(repo_root, main_ref)
    if not main_head:
        out["reason_code"] = "main_head_unknown"
        out["detail"] = err
        return out
    out["main_head"] = main_head
    if not merged:
        out["reason_code"] = "merge_commit_missing"
        out["detail"] = "merge_commit 必填：没有 merge commit 无法证明已合入 refs/heads/main"
        return out
    if not _SHA_FULL_RE.fullmatch(merged):
        out["reason_code"] = "merge_commit_invalid"
        out["detail"] = f"merge_commit 不是完整提交 SHA：{merged[:40]!r}"
        return out
    rc, rev_out, rev_err = _git(repo_root, "rev-parse", "--verify", f"{merged}^{{commit}}")
    if rc != 0 or not rev_out.strip():
        out["reason_code"] = "merge_commit_unknown"
        out["detail"] = f"merge_commit {merged[:12]} 不存在于仓库：{(rev_err or '').strip()[:160]}"
        return out
    rc, _out, err = _git(repo_root, "merge-base", "--is-ancestor", merged, main_head)
    if rc == 1:
        full_ref = _main_ref_full(main_ref)
        out["reason_code"] = "merge_not_on_main"
        out["detail"] = (
            f"merge_commit {merged[:12]} 不在 {full_ref}（{main_head[:12]}）的历史中："
            f"可能在 detached HEAD 上执行了 merge（只移动 HEAD，未移动 {full_ref}），"
            f"或尚未真正合入 main。请先把 {full_ref} 前进到该提交（如 "
            f"git switch main && git merge --ff-only {merged[:12]}）后再登记。"
        )
        return out
    if rc != 0:
        out["reason_code"] = "main_probe_failed"
        out["detail"] = f"git merge-base 核验失败（rc={rc}）：{(err or '').strip()[:160]}"
        return out
    head = out["head_sha"]
    if not _SHA_FULL_RE.fullmatch(head):
        out["reason_code"] = "head_sha_invalid"
        out["detail"] = f"lane 候选 head_sha 缺失或不是完整提交 SHA：{head[:40]!r}"
        return out
    rc, _out, err = _git(repo_root, "merge-base", "--is-ancestor", head, merged)
    if rc == 1:
        out["reason_code"] = "merge_commit_missing_candidate"
        out["detail"] = (
            f"merge_commit {merged[:12]} 不包含 lane 候选 {head[:12]}："
            "该提交不是这条 lane 的合并结果"
        )
        return out
    if rc != 0:
        out["reason_code"] = "main_probe_failed"
        out["detail"] = f"git merge-base 核验失败（rc={rc}）：{(err or '').strip()[:160]}"
        return out
    out["ok"] = True
    return out


def _check(check: str, ok: bool, reason_code: str, evidence: dict) -> dict:
    return {
        "check": check,
        "verdict": "pass" if ok else "fail",
        "reason_code": "" if ok else reason_code,
        "evidence": evidence,
    }


# ---------------- 失败分诊（纯函数，零 I/O） ----------------

CHECK_ORDER = (CHECK_BASE, CHECK_MERGE_TREE, CHECK_PATHS, CHECK_VERIFY)

#: failure_class 取值域封闭（R1-c）。未知 reason_code 一律落 env_config（RULE-AI-30）。
FAILURE_CLASSES = (
    "env_transient",
    "env_config",
    "needs_rebase",
    "verify_missing",
    "true_conflict",
    "needs_serialize",
)

#: 可直接按 reason_code 定类的码；需要 rc 上下文才能定类的码在 classify_failure 内分支处理。
_STATIC_FAILURE_CLASS = {
    "base_stale": "needs_rebase",
    "verify_required": "verify_missing",
    "verify_stale": "verify_missing",
    "verify_invalid": "verify_missing",
    "verify_expired": "verify_missing",
    "verify_layer_not_enabled": "env_config",
    "merge_conflict": "true_conflict",
    "paths_overlap": "needs_serialize",
}

#: 只有 env_transient 允许自动重投（R3-a：true_conflict 永不自动重投）。
_AUTO_RETRY_CLASSES = frozenset({"env_transient"})

#: 下游码 → 上游主因；只用于 cascade_of 标注，不参与计数（避免一因多计）。
_CASCADE_OF = {"merge_tree_unavailable": "main_head_unknown"}

#: stderr 关键词 → 类别。刻意收窄：'lock' 会误命中 'blocked'，故只认 index.lock/lock file。
_ENV_CONFIG_HINTS = (
    "not a git repository",
    "does not exist",
    "no such file",
    "not configured",
    "unknown revision",
    "bad revision",
)
_ENV_TRANSIENT_HINTS = (
    "timed out",
    "timeout",
    "index.lock",
    "lock file",
    "could not lock",
    "resource temporarily unavailable",
    "connection reset",
    "connection refused",
)


def _stderr_hint_kind(stderr: str) -> tuple[str, str]:
    """把 stderr 归到 env_config / env_transient；无法归类时 return stderr_unclassified 由调用方 fail-closed。"""
    low = (stderr or "").lower()
    for hint in _ENV_CONFIG_HINTS:
        if hint in low:
            return "env_config", f"stderr:{hint}"
    for hint in _ENV_TRANSIENT_HINTS:
        if hint in low:
            return "env_transient", f"stderr:{hint}"
    return "", "stderr_unclassified"


def _classify_main_head_unknown(evidence: dict) -> tuple[str, str]:
    """区分「配置错」与「临时失败」。信息不足一律 env_config——不把不确定当成可重试。"""
    rc = evidence.get("rc")
    if rc is None:
        return "env_config", "rc_missing"
    if isinstance(rc, int) and rc < 0:
        return "env_config", "probe_unwired"
    kind, hint = _stderr_hint_kind(str(evidence.get("stderr_tail") or ""))
    return (kind or "env_config"), hint


def _evidence_hint(evidence: dict) -> str:
    """生成 ≤200 字符的可读证据摘要（R1-b：rc + stderr_tail）。"""
    if not isinstance(evidence, dict):
        return ""
    parts: list[str] = []
    if "rc" in evidence:
        parts.append(f"rc={evidence.get('rc')}")
    tail = str(evidence.get("stderr_tail") or "").strip()
    if tail:
        parts.append(f"stderr_tail={tail[:200]}")
    if evidence.get("rc_missing"):
        parts.append("rc_missing=true")
    return " ".join(parts)[:200]


def classify_failure(entry: dict) -> dict:
    """把一条队列项失败分诊为「主因 + 类别 + 是否可自动重试」。纯读，不写盘、不读盘。

    主因按机检顺序取第一个 verdict!=pass 的项（使历史数据可回算）；无 last_preflight
    时退回 failure_reasons 首个码。未知码落 env_config（RULE-AI-30 fail-closed）。
    """
    empty = {
        "primary_check": "",
        "primary_reason": "",
        "failure_class": "",
        "retryable": False,
        "cascade_of": "",
        "evidence_hint": "",
    }
    lf = (entry or {}).get("last_preflight") or {}
    checks = [c for c in (lf.get("checks") or []) if isinstance(c, dict)]
    by_name = {str(c.get("check")): c for c in checks}
    failed = [c for c in checks if str(c.get("verdict")) != "pass"]

    primary = next(
        (by_name[n] for n in CHECK_ORDER if n in by_name and str(by_name[n].get("verdict")) != "pass"),
        None,
    )
    if primary is not None:
        primary_check = str(primary.get("check") or "")
        primary_reason = str(primary.get("reason_code") or "")
        evidence = primary.get("evidence") or {}
    else:
        reasons = [
            str(r).strip() for r in (entry or {}).get("failure_reasons") or [] if str(r).strip()
        ]
        if not reasons:
            return empty
        primary_check = ""
        primary_reason = reasons[0]
        evidence = {}

    evidence = evidence if isinstance(evidence, dict) else {}
    if primary_reason == "main_head_unknown":
        failure_class, hint_kind = _classify_main_head_unknown(evidence)
    elif primary_reason == "merge_tree_unavailable":
        # 设计书 §4.2：能成为主因说明 base 机检已过（main_head 有值），
        # 无法归类 stderr 时按「临时环境失败」处置（可重投）；能归类则尊重 stderr。
        kind, hint_kind = _stderr_hint_kind(str(evidence.get("stderr_tail") or ""))
        failure_class = kind or "env_transient"
    elif primary_reason in _STATIC_FAILURE_CLASS:
        failure_class = _STATIC_FAILURE_CLASS[primary_reason]
        hint_kind = ""
    else:
        failure_class, hint_kind = "env_config", f"unknown_reason_code={primary_reason}"

    base_hint = _evidence_hint(evidence)
    evidence_hint = " ".join(p for p in (base_hint, hint_kind) if p)[:200]

    cascade_of = ""
    if primary_reason != "merge_tree_unavailable":
        for other in failed:
            if _CASCADE_OF.get(str(other.get("reason_code") or "")) == primary_reason:
                cascade_of = primary_reason
                break

    if failure_class not in FAILURE_CLASSES:  # 取值域外的实现错误也 fail-closed
        failure_class = "env_config"

    return {
        "primary_check": primary_check,
        "primary_reason": primary_reason,
        "failure_class": failure_class,
        "retryable": failure_class in _AUTO_RETRY_CLASSES,
        "cascade_of": cascade_of,
        "evidence_hint": evidence_hint,
    }


def check_base_main_current(entry: dict, main_head: str, probe: dict | None = None) -> dict:
    """机检 a: lane.base_main_sha 是否为当前 main head。不是则 stale（fail-closed，未知也算不通过）。

    probe: 本次 main head 探测的 rc/stderr（可选）。缺失时 evidence 不带 rc，
    classify_failure 会按 rc_missing 落 env_config 而非猜测可重试。
    """
    base = str(entry.get("base_main_sha") or "").strip()
    if not main_head:
        evidence: dict = {"entry_base": base}
        if probe:
            evidence["rc"] = probe.get("rc")
            evidence["stderr_tail"] = probe.get("stderr_tail")
            evidence["command"] = probe.get("command")
        return _check(CHECK_BASE, False, "main_head_unknown", evidence)
    if base != main_head:
        return _check(
            CHECK_BASE, False, "base_stale", {"entry_base": base, "main_head": main_head}
        )
    return _check(CHECK_BASE, True, "", {"entry_base": base, "main_head": main_head})


def merge_tree_conflicts_detail(
    repo_root: str, main_head: str, head_sha: str
) -> tuple[list[str], bool, int, str]:
    """同 merge_tree_conflicts，但保留 rc/stderr（R1-b：环境配置错与临时失败必须可区分）。"""
    if not head_sha:
        return [], False, 0, "head_sha 为空"
    if not main_head:
        return [], False, 0, "main_head 为空"
    rc, out, err = _git(
        repo_root, "merge-tree", "--write-tree", "--name-only", main_head, head_sha
    )
    if rc == 0:
        return [], True, 0, ""
    if rc == 1:  # 有冲突: 首行是 tree oid，其后为冲突文件名
        conflicts = [ln.strip() for ln in out.splitlines()[1:] if ln.strip()]
        return conflicts, True, 1, ""
    stderr_tail = (err or "").strip()[:200]
    logger.warning("merge-tree 预检不可用: rc=%s stderr=%s", rc, stderr_tail)
    return [], False, rc, stderr_tail


def merge_tree_conflicts(repo_root: str, main_head: str, head_sha: str) -> tuple[list[str], bool]:
    """git merge-tree --write-tree --name-only 零副作用预检（不建 worktree、不动 index、不写 ref）。

    返回 (conflicts, available): available=False 表示 git 不可用/语法不支持（fail-closed，
    调用方按"预检不可用"处理，不得当作无冲突）。
    """
    conflicts, available, _rc, _stderr = merge_tree_conflicts_detail(
        repo_root, main_head, head_sha
    )
    return conflicts, available


def check_merge_tree_clean(repo_root: str, entry: dict, main_head: str) -> dict:
    """机检 b: 该 lane 与当前 main 是否冲突（真实树级预检，独立于 paths 声明）。"""
    theirs = str(entry.get("head_sha") or "").strip()
    if not theirs:
        return _check(CHECK_MERGE_TREE, False, "head_missing", {"head_sha": ""})
    conflicts, available, rc, stderr_tail = merge_tree_conflicts_detail(
        repo_root, main_head, theirs
    )
    if not available:
        return _check(
            CHECK_MERGE_TREE,
            False,
            "merge_tree_unavailable",
            {
                "command": "git merge-tree --write-tree --name-only",
                "main_head": main_head,
                "rc": rc,
                "stderr_tail": stderr_tail,
            },
        )
    if conflicts:
        return _check(CHECK_MERGE_TREE, False, "merge_conflict", {"conflicts": conflicts})
    return _check(CHECK_MERGE_TREE, True, "", {"main_head": main_head, "head_sha": theirs})


def check_paths_disjoint(
    entry: dict, others: list[dict], *, skipped_terminal_lanes: list[dict] | None = None
) -> dict:
    """机检 c: lane 声明 paths 与其他在途队列项的 paths 是否交叉（复用 task_claim.overlapping_paths）。

    EVO-20261127-9fd075f9: lane 账本已终态（merged/closed/abandoned）的遗留队列项
    由 run_preflight 在快照阶段剔除，不进 others；``skipped_terminal_lanes`` 把被
    剔除者写进 evidence（可审计、不静默）。lane 账本不可读时不剔除（fail-closed），
    evidence 无该键。
    """
    mine = [str(p) for p in entry.get("paths") or []]
    overlaps: list[dict] = []
    for other in others:
        hits = overlapping_paths(mine, [str(p) for p in other.get("paths") or []])
        if hits:
            shared = sorted({a for a, _ in hits} | {b for _, b in hits})
            overlaps.append({"lane_id": other.get("lane_id"), "shared_paths": shared})
    if overlaps:
        return _check(CHECK_PATHS, False, "paths_overlap", {"overlaps": overlaps})
    evidence: dict = {"checked_against": [str(o.get("lane_id")) for o in others]}
    if skipped_terminal_lanes:
        evidence["skipped_terminal_lanes"] = skipped_terminal_lanes
    return _check(CHECK_PATHS, True, "", evidence)


def _split_others_by_lane_terminal(
    rows: list[dict], entry: dict, audit_dir: str
) -> tuple[list[dict], list[dict]]:
    """在途队列行快照，并剔除 lane 账本已终态的遗留行（EVO-20261127-9fd075f9）。

    终态（merged/closed/abandoned）lane 的队列项永远不会被 confirm 合入，
    不是真实串行冲突源；2026-11-27 实测 closed lane 的 ready_for_confirm 遗留项
    把共享 paths 的新入队全部挡成 paths_overlap（假阻塞）。fail-closed 边界：
    只在「明确读到终态」时剔除；lane 账本缺失/读失败/坏行导致的不可判定
    一律保留原行（与预检整体 fail-closed 口径一致）。

    返回 (others, skipped_terminal_lanes)：后者供机检 c 写进 evidence 披露，
    不静默。
    """
    others_all = [
        dict(r) for r in rows
        if r is not entry
        and str(r.get("status")) not in QUEUE_TERMINAL_STATUSES
    ]
    lane_map = _read_lane_statuses(audit_dir)
    skipped: list[dict] = []
    for r in others_all:
        lid = str(r.get("lane_id") or "")
        lane_st = str(lane_map.get(lid) or "")
        if lane_st in _LANE_TERMINAL_STATUSES:
            skipped.append({"lane_id": lid, "lane_status": lane_st})
    skipped_ids = {s["lane_id"] for s in skipped}
    others = [
        r for r in others_all
        if str(r.get("lane_id") or "") not in skipped_ids
    ]
    return others, skipped


def _read_lane_statuses(audit_dir: str) -> dict[str, str]:
    """只读 audit_dir/lanes.jsonl → {lane_id: status}（同 id 取最后一行=最新）。

    口径与 goal_coordination._lane_status_map 一致（刻意不 import——两模块
    顶层互依赖会新增 runtime 环，R9-P2-06a 恒 0 终态）。文件缺失/读失败/
    坏行返回空映射：调用方对「查不到状态」的行一律保留（fail-closed），
    不把「读不到」冒充「已判定终态」。
    """
    path = Path(audit_dir) / "lanes.jsonl"
    out: dict[str, str] = {}
    if not path.exists():
        return out
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    row = json.loads(raw)
                except json.JSONDecodeError:
                    return {}
                if not isinstance(row, dict) or not row.get("lane_id"):
                    return {}
                lid = str(row["lane_id"])
                status = str(row.get("status") or "")
                if lid in out or status not in {"open", "active", "verifying", "merging", *_LANE_TERMINAL_STATUSES}:
                    return {}
                out[lid] = status
    except OSError:
        return {}
    return out


def _parse_iso(raw: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None


VERIFY_LAYER_DISABLED = "verify_layer_not_enabled"


def verify_layer_status(receipts_path: str | Path) -> dict:
    """verify 凭证层的**自述**状态（EVO-20261105-501db776 立项；7782d438 补签发者）。

    EVO-20261106-7782d438 起，签发者 = ``issue_verify_receipt``（受管 Host
    审查 PASS、浏览器人工批准后由 Host 调用；普通 Agent 沙箱禁止直接写账本）。此前生产代码
    只有 ``load_receipts`` 一个读者、零写入者，机检 d 对任何 lane 恒 fail。

    区分「层未启用」与「凭证缺失/过期/stale」仍必要：前者无论重试、重验还是
    重新登记 lane 都不会变绿（尚未签发过任何凭证），调用方不该为此反复消耗
    lane 登记与提交成本。
    """
    count = 0
    file_exists = False
    if receipts_path:
        receipts_file = Path(receipts_path)
        file_exists = receipts_file.exists()
        if file_exists:
            count = len(load_receipts(receipts_file))
    enabled = count > 0
    out = {
        "enabled": enabled,
        "receipts_path": str(receipts_path or ""),
        "file_exists": file_exists,
        "receipt_count": count,
    }
    if not enabled:
        out["detail"] = (
            "verify 层未启用（尚无任何已签发凭证）；签发者=issue_verify_receipt"
            "（merge-review-gate PASS 后签发），不代表本次改动验证失败"
        )
    return out


def check_verify_covers_base(
    entry: dict, receipts: dict[str, dict], *, layer: dict | None = None
) -> dict:
    """机检 d: 验证凭证 verify_ref 是否覆盖当前 base_main_sha（不覆盖则要求重验，fail-closed）。

    ``layer`` 为 ``verify_layer_status`` 的投影；层未启用时直接给出
    ``verify_layer_not_enabled``，避免把「谁都没法发凭证」误报成「你少发了一张凭证」。
    """
    layer_disabled = layer is not None and not layer.get("enabled")
    ref = str(entry.get("verify_ref") or "").strip()
    if not ref:
        if layer_disabled:
            return _check(
                CHECK_VERIFY,
                False,
                VERIFY_LAYER_DISABLED,
                {"detail": "verify 层未启用（无签发者）；补 verify_ref 也不会通过"},
            )
        return _check(CHECK_VERIFY, False, "verify_required", {"detail": "lane 未携带验证凭证"})
    receipt = receipts.get(ref)
    if receipt is None:
        if layer_disabled:
            return _check(
                CHECK_VERIFY,
                False,
                VERIFY_LAYER_DISABLED,
                {"verify_ref": ref, "detail": (layer or {}).get("detail", "")},
            )
        return _check(
            CHECK_VERIFY, False, "verify_required", {"verify_ref": ref, "detail": "凭证未找到"}
        )
    if str(receipt.get("lane_id") or "") != str(entry.get("lane_id") or ""):
        return _check(
            CHECK_VERIFY,
            False,
            "verify_invalid",
            {"verify_ref": ref, "detail": "凭证不属于该 lane"},
        )
    if str(receipt.get("result") or "").strip().lower() != "pass":
        return _check(
            CHECK_VERIFY,
            False,
            "verify_invalid",
            {"verify_ref": ref, "result": receipt.get("result")},
        )
    created = _parse_iso(receipt.get("created_at"))
    if created is None:
        return _check(
            CHECK_VERIFY, False, "verify_invalid", {"verify_ref": ref, "detail": "created_at 不可解析"}
        )
    ttl = receipt.get("ttl_s")
    if not ttl:
        # 无 ttl_s 不等于「永不过期」：有效期不可判定时按无效处理（fail-closed，
        # 与 lane_gate._within_ttl 的 D3/F8 口径一致）。
        return _check(
            CHECK_VERIFY,
            False,
            "verify_invalid",
            {"verify_ref": ref, "detail": "ttl_s 缺失（有效期不可判定，按无效处理）"},
        )
    try:
        now = system_local_now()
        if created > now or now > created + timedelta(seconds=int(ttl)):
            return _check(CHECK_VERIFY, False, "verify_expired", {"verify_ref": ref})
    except (TypeError, ValueError, OverflowError):
        return _check(
            CHECK_VERIFY, False, "verify_invalid", {"verify_ref": ref, "detail": "ttl 不可解析"}
        )
    rbase = str(receipt.get("base_sha") or "").strip()
    base = str(entry.get("base_main_sha") or "").strip()
    if rbase != base:
        return _check(
            CHECK_VERIFY,
            False,
            "verify_stale",
            {"verify_ref": ref, "receipt_base": rbase, "entry_base": base},
        )
    # New Host-issued receipts bind the exact candidate as well as its base.
    # Preserve legacy non-Host receipt semantics; never reuse a Host receipt
    # with a missing or changed candidate head.
    rhead = str(receipt.get("head_sha") or "").strip()
    head = str(entry.get("head_sha") or "").strip()
    evidence = str(receipt.get("evidence") or "")
    import re

    from llm_loop.tools.review_risk import LOCAL_EVIDENCE_PREFIX, LOCAL_VALIDATOR

    local_validation = evidence.startswith(LOCAL_EVIDENCE_PREFIX)
    if local_validation and (
        receipt.get("scope") != "local_merge" or receipt.get("reviewer") != LOCAL_VALIDATOR
        or receipt.get("carryover_of")
        or not re.fullmatch(r"host-local-validation:host-local-validation-v1:[0-9a-f]{64}:request:ESC-[^:]+:approver:web:session:.+", evidence)
    ):
        return _check(CHECK_VERIFY, False, "verify_invalid", {"verify_ref": ref, "detail": "invalid local validation receipt"})
    host_issued = local_validation or evidence.startswith(("host-review:", "host-code-review-reuse:"))
    # Host 回执必须绑定完整 candidate：缺 rhead 或 entry 缺 head 都判 stale，
    # 不留「回执带 head、entry 空 head」的静默放行窗口。legacy（非 Host）行只有
    # base 契约，entry 不带 head 照旧通过；但双方都有值时不一致仍判 stale。
    if ((host_issued and (not rhead or not head or rhead != head))
            or (rhead and head and rhead != head)):
        return _check(CHECK_VERIFY, False, "verify_stale",
                      {"verify_ref": ref, "receipt_head": rhead, "entry_head": head})
    return _check(
        CHECK_VERIFY, True, "", {"verify_ref": ref, "base_sha": rbase, "scope": receipt.get("scope", "")}
    )


def load_receipts(path: Path) -> dict[str, dict]:
    """加载验证凭证（receipt_id → 行）。文件缺失/行损坏按"凭证不存在"处理（fail-closed 落到 verify_required）。"""
    out: dict[str, dict] = {}
    if not path or not path.exists():
        return out
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    row = json.loads(raw)
                except json.JSONDecodeError:
                    logger.warning("verify_receipts 存在不可解析行（按凭证缺失处理）: %s", path)
                    continue
                if isinstance(row, dict) and row.get("receipt_id"):
                    out[str(row["receipt_id"])] = row
    except OSError:
        logger.warning("verify_receipts 读取失败（按凭证缺失处理）: %s", path, exc_info=True)
    return out


def _patch_id_series(repo: Path, base: str, head: str) -> list[str] | None:
    """``base..head`` 逐提交 patch-id 序列（git patch-id --verbatim，位级严格）。

    返回 ``None`` 表示判不了（git 失败 / ref 不可解析 / git 版本不支持
    ``--verbatim``）——调用方按 fail-closed 处理，绝不把"读不出来"当成
    "相等"。空 diff 提交（rebase 后内容为空）无 patch-id，跳过：无内容即无
    语义变化。

    ``--verbatim``（审查 P1，2026-11-11）：裸 ``git patch-id`` 忽略空白
    差异——而 Python 缩进即语义，空白级变化必须判非 replay。``--verbatim``
    保留空白原样参与 hash（与 --stable/--unstable 互斥，单用即位级严格）；
    git < 2.32 不支持该开关 ⇒ patch-id 报错 ⇒ 本函数返回 None ⇒
    fail-closed 走原全量通道。

    仅含二进制文件的提交无 patch-id（跳过）——此类提交的 replay 等效性
    由路径不相交判据兜底（R7 审查 P2-3，已在 assess_rebase_replay docstring
    记录）。全部 git 输出用 errors="strict" 解码，非 UTF-8（如未加引号的
    坏路径名）抛 UnicodeDecodeError 时按"判不了"返回 None（R7 P2-1：
    text=True 会把解码异常变成未捕获逃逸，违反本函数 None 契约）。
    """
    if not base or not head:
        return None  # 空 rev 会让 base.. 解析为 HEAD——误导性范围，直接判不了
    try:
        revs = subprocess.run(
            ["git", "-C", str(repo), "rev-list", "--reverse", "--no-merges",
             f"{base}..{head}"],
            capture_output=True, check=False,
        )
        if revs.returncode != 0:
            return None
        rev_shas = revs.stdout.decode("utf-8", errors="strict").split()
        series: list[str] = []
        for sha in rev_shas:
            show = subprocess.run(
                ["git", "-C", str(repo), "show", "--pretty=format:", "--no-color", sha],
                capture_output=True, check=False,
            )
            if show.returncode != 0:
                return None
            pid = subprocess.run(
                ["git", "-C", str(repo), "patch-id", "--verbatim"],
                input=show.stdout, capture_output=True, check=False,
            )
            if pid.returncode != 0:
                return None
            parts = pid.stdout.decode("utf-8", errors="strict").split()
            if parts:
                series.append(parts[0])
        return series
    except UnicodeDecodeError:
        return None


def _diff_paths(repo: Path, a: str, b: str) -> list[str] | None:
    """``a..b`` 触碰的路径清单（git diff --name-only）。判不了返回 None。

    strict 解码：非 UTF-8 路径名按"判不了"返回 None（R7 审查 P2-1，
    与 _patch_id_series 的 None 契约一致）。
    """
    proc = subprocess.run(
        ["git", "-C", str(repo), "diff", "--name-only", a, b],
        capture_output=True, check=False,
    )
    if proc.returncode != 0:
        return None
    try:
        out = proc.stdout.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    return sorted(line for line in out.splitlines() if line.strip())


def assess_rebase_replay(
    repo_path: str | Path,
    *,
    old_base: str,
    old_head: str,
    new_base: str,
    new_head: str,
) -> dict:
    """EVO-20261111-c273f61c：判定一次 rebase 是否为「纯 replay + 路径不相交」。

    双判据（全部机检，fail-closed）：
    1. 纯 replay —— rebase 前后 lane 提交序列的 patch-id 序列逐位相等
       （patch-id 只看 diff 内容，位级相同才算 replay；任何冲突解决、
       内容微调、新增提交都会改变序列）；
    2. 路径不相交 —— base 前进段（old_base..new_base）触碰的路径与 lane
       在新 base 上的改动路径（new_base..new_head）无交集。

    两判据同时成立 ⇒ lane 的 diff 在新 base 上的语义与原验证时完全一致，
    允许降级重验（carryover 凭证）而非全量重跑。任何一项判不了
    （git 失败 / ref 不存在 / 空提交序列 / 非 UTF-8 输出 / 范围含 merge
    提交）⇒ eligible=False，走原全量通道。

    已知边界（R7 审查 P2-3）：仅含二进制文件的提交无 patch-id（跳过），
    此类提交的 replay 等效性由路径不相交判据兜底——若上游前进段触碰了
    同一二进制路径，路径判据会拒绝；若不相交，二进制内容未被上游改变。
    """
    repo = Path(repo_path)
    old_ids = _patch_id_series(repo, old_base, old_head)
    new_ids = _patch_id_series(repo, new_base, new_head)
    if old_ids is None or new_ids is None:
        return {
            "eligible": False,
            "reason": "fail_closed:patch_id_unavailable",
            "patch_ids_match": None,
            "paths_disjoint": None,
            "commit_count": 0,
            "base_advance_paths": [],
            "lane_paths": [],
        }
    adv = _diff_paths(repo, old_base, new_base)
    lane_paths = _diff_paths(repo, new_base, new_head)
    if adv is None or lane_paths is None:
        return {
            "eligible": False,
            "reason": "fail_closed:paths_unavailable",
            "patch_ids_match": old_ids == new_ids,
            "paths_disjoint": None,
            "commit_count": len(new_ids),
            "base_advance_paths": adv or [],
            "lane_paths": lane_paths or [],
        }
    # merge 提交对 patch-id 序列不可见（--no-merges 只 hash 非merge提交）：
    # 范围内含 merge ⇒ 其 resolution 变化逃过判据，整段判不了（R5 审查 P2）。
    for label, base, head in (("old", old_base, old_head), ("new", new_base, new_head)):
        merges = subprocess.run(
            ["git", "-C", str(repo), "rev-list", "--merges", f"{base}..{head}"],
            capture_output=True, text=True, check=False,
        )
        if merges.returncode != 0 or merges.stdout.strip():
            return {
                "eligible": False,
                "reason": (
                    f"fail_closed:merge_unverifiable:{label}"
                    if merges.returncode == 0
                    else f"fail_closed:merge_check_failed:{label}"
                ),
                "patch_ids_match": old_ids == new_ids,
                "paths_disjoint": None if merges.returncode != 0 else not (
                    set(adv) & set(lane_paths)
                ),
                "commit_count": len(new_ids),
                "base_advance_paths": adv,
                "lane_paths": lane_paths,
            }
    patch_ids_match = old_ids == new_ids
    overlap = sorted(set(adv) & set(lane_paths))
    paths_disjoint = not overlap
    if not new_ids:
        return {
            "eligible": False,
            "reason": "fail_closed:empty_lane_series",
            "patch_ids_match": patch_ids_match,
            "paths_disjoint": paths_disjoint,
            "commit_count": 0,
            "base_advance_paths": adv,
            "lane_paths": lane_paths,
        }
    eligible = patch_ids_match and paths_disjoint
    reason = ""
    if not patch_ids_match:
        reason = "patch_ids_differ"
    elif not paths_disjoint:
        reason = f"paths_overlap:{','.join(overlap)}"
    return {
        "eligible": eligible,
        "reason": reason,
        "patch_ids_match": patch_ids_match,
        "paths_disjoint": paths_disjoint,
        "commit_count": len(new_ids),
        "base_advance_paths": adv,
        "lane_paths": lane_paths,
    }


def _validate_carryover(
    receipts_path: str | Path,
    *,
    carryover_of: str,
    lane_id: str,
    repo_path: str | Path,
    old_base: str,
    old_head: str,
    new_base: str,
    new_head: str,
) -> dict:
    """carryover 签发前的全部 fail-closed 校验（EVO-20261111-c273f61c）。

    校验链（任一不过 raise ValueError，绝不部分通过）：
    源凭证存在且同 lane → result=pass → base_sha 精确等于 old_base →
    head_sha 必须有记录且等于 old_head（缺失即拒：空值静默跳过绑定会让
    旧格式凭证携带未知范围，R5 审查 P1）→ TTL 可判定且未过期 →
    ``assess_rebase_replay`` 判据（--verbatim patch-id 纯 replay + 路径
    不相交 + 无 merge）机检复跑通过。返回 replay 判据评估结果。
    """
    if not repo_path or not old_base or not old_head:
        raise ValueError(
            "carryover 签发需要 repo_path/old_base/old_head（fail-closed：判据必须机检复跑）"
        )
    src = load_receipts(Path(receipts_path)).get(str(carryover_of))
    if src is None or str(src.get("lane_id") or "") != str(lane_id):
        raise ValueError(f"carryover 源凭证不存在或不属于该 lane: {carryover_of}")
    if str(src.get("evidence") or "").startswith("host-local-validation:"):
        raise ValueError("local_validation_requires_exact_candidate_recheck")
    if str(src.get("result") or "").strip().lower() != "pass":
        raise ValueError(f"carryover 源凭证不是 pass: {carryover_of}")
    if str(src.get("base_sha") or "") != str(old_base):
        raise ValueError(
            f"carryover 源凭证 base_sha 与 old_base 不符: "
            f"{src.get('base_sha')} != {old_base}（凭证不覆盖被评估范围）"
        )
    src_head = str(src.get("head_sha") or "")
    if not src_head:
        raise ValueError(
            f"carryover 源凭证 head_sha 缺失（范围不可判定，fail-closed）: {carryover_of}"
        )
    if src_head != str(old_head):
        raise ValueError(
            f"carryover 源凭证 head_sha 与 old_head 不符: "
            f"{src_head} != {old_head}（凭证不覆盖被评估范围）"
        )
    created = _parse_iso(src.get("created_at"))
    src_ttl = src.get("ttl_s")
    if created is None or not src_ttl:
        raise ValueError("carryover 源凭证有效期不可判定（fail-closed）")
    try:
        expired = system_local_now() > created + timedelta(seconds=int(src_ttl))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("carryover 源凭证 ttl 不可解析（fail-closed）") from None
    if expired:
        raise ValueError(f"carryover 源凭证已过期: {carryover_of}")
    assessment = assess_rebase_replay(
        repo_path,
        old_base=old_base,
        old_head=old_head,
        new_base=new_base,
        new_head=new_head,
    )
    if not assessment.get("eligible"):
        raise ValueError(
            "carryover 判据未满足（拒绝签发，走原全量重验）: "
            f"{assessment.get('reason')}"
        )
    return assessment


def _append_verify_receipt_row(path: Path, row: dict) -> None:
    """Append-only owner-controlled audit write; reject symlinks and hardlinks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
            or parent.st_mode & 0o022):
        raise PermissionError("verify receipt audit directory is not owner-controlled")
    fd = os.open(
        path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
    )
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o022):
            raise PermissionError("verify receipt file ownership/type invalid")
        fcntl.flock(fd, fcntl.LOCK_EX)
        with os.fdopen(fd, "a", encoding="utf-8", closefd=False) as fh:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    finally:
        os.close(fd)


def issue_verify_receipt(
    receipts_path: str | Path,
    *,
    lane_id: str,
    base_sha: str,
    scope: str = "",
    ttl_s: int = 86400,
    result: str = "pass",
    head_sha: str = "",
    reviewer: str = "",
    evidence: str = "",
    carryover_of: str = "",
    repo_path: str | Path = "",
    old_base: str = "",
    old_head: str = "",
) -> dict:
    """EVO-20261106-7782d438：verify 凭证签发者（append-only JSONL）。

    历史缺陷：verify 层只有读者（``load_receipts``/``check_verify_covers_base``）
    没有写入者，``lane_queue_submit`` 机检 d 对任何 lane 恒
    ``verify_layer_not_enabled``——每次提交浪费一次 lane 登记 + 一条不可逆
    队列项（2026-11-06 实测 mq-34e40005 / mq-3cf58f44）。

    幂等键 ``receipt_id = f"{lane_id}:{base_sha[:8]}"``（末行胜出）；签发面
    约定 merge-review-gate PASS 后调用，凭证须对应真实审查。

    EVO-20261111-c273f61c carryover：``carryover_of`` 指向同 lane 原 base 的
    pass 凭证，校验链全在 ``_validate_carryover``（签发侧强制机检复跑，读侧
    ``check_verify_covers_base`` 语义不变）。
    """
    if not lane_id or not base_sha:
        raise ValueError("issue_verify_receipt 需要 lane_id 与 base_sha（fail-closed）")
    row = {
        "receipt_id": f"{lane_id}:{str(base_sha)[:8]}",
        "lane_id": str(lane_id),
        "base_sha": str(base_sha),
        "head_sha": str(head_sha or ""),
        "result": str(result or "pass").strip().lower(),
        "scope": str(scope or ""),
        "reviewer": str(reviewer or ""),
        "evidence": str(evidence or ""),
        "created_at": system_local_now_iso(),
        "ttl_s": int(ttl_s),
        "evo": "EVO-20261106-7782d438",
    }
    if carryover_of:
        assessment = _validate_carryover(
            receipts_path,
            carryover_of=carryover_of, lane_id=lane_id,
            repo_path=repo_path, old_base=old_base, old_head=old_head,
            new_base=str(base_sha), new_head=str(head_sha or ""),
        )
        row["carryover_of"] = str(carryover_of)
        row["evo"] = "EVO-20261111-c273f61c"
        row["replay_evidence"] = {
            "patch_ids_match": assessment.get("patch_ids_match"),
            "paths_disjoint": assessment.get("paths_disjoint"),
            "commit_count": assessment.get("commit_count"),
            "base_advance_paths": assessment.get("base_advance_paths"),
            "lane_paths": assessment.get("lane_paths"),
        }
    _append_verify_receipt_row(Path(receipts_path), row)
    return row


# ---------------- 存储 ----------------


class MergeQueueStore:
    """merge_queue.jsonl 当前态 + merge_queue_events.jsonl 事件的存储层（与 LaneStore 同构）."""

    def __init__(
        self,
        audit_dir: str | Path,
        *,
        repo_root: str = "",
        main_ref: str = "main",
        receipts_path: str | Path | None = None,
        create: bool = True,
    ) -> None:
        self._dir = Path(audit_dir)
        # 只读消费者（lane_queue_status / lane_merge_advice / lane_gate_check）
        # 传 create=False：目录不存在也不建，保持「只读工具零写副作用」。
        if create:
            self._dir.mkdir(parents=True, exist_ok=True)
        # 命名与 lanes 账本一致：无后缀 = 当前态（读的唯一权威源），_events = 只追加事件。
        self._state_path = self._dir / "merge_queue.jsonl"
        self._event_path = self._dir / "merge_queue_events.jsonl"
        # Submit may supply an absolute root while confirm/done inherit the
        # host's ~/ workspace. Normalize once for every existing Git check.
        # Keep an unconfigured root empty: never fall back to process cwd.
        root = str(repo_root or "")
        self.repo_root = os.path.realpath(os.path.expanduser(root)) if root else ""
        self.main_ref = str(main_ref or "main")
        self.receipts_path = (
            Path(receipts_path) if receipts_path is not None else self._dir / "verify_receipts.jsonl"
        )

    # ---------------- 写入 ----------------

    def enqueue(
        self,
        *,
        lane_id: str,
        branch: str = "",
        head_sha: str = "",
        base_main_sha: str = "",
        paths: list[str] | None = None,
        verify_ref: str = "",
        slot_owner: str = "",
        lane_record: dict | None = None,
    ) -> dict:
        """入队（lane 快照落账）。lane_record 可传 LaneStore.get() 的行，显式 kwargs 优先。"""
        rec = lane_record or {}
        lane_id = str(lane_id or rec.get("lane_id") or "").strip()
        branch = str(branch or rec.get("branch") or "").strip()
        head_sha = str(head_sha or rec.get("head_sha") or "").strip()
        base = str(base_main_sha or rec.get("base_main_sha") or "").strip()
        paths = paths if paths is not None else (rec.get("paths") or [])
        verify_ref = str(verify_ref or rec.get("verify_ref") or "").strip()
        if not lane_id:
            raise MergeQueueConstraintError("lane_id 必填")
        if not branch:
            raise MergeQueueConstraintError("branch 必填")
        if not head_sha:
            raise MergeQueueConstraintError("head_sha 必填（无 head 无法预检）")
        if not base:
            raise MergeQueueConstraintError("base_main_sha 必填（无法判定 stale）")

        # A model-supplied override may describe a different candidate. Such
        # a queue entry cannot authorize automatic closure of the Lane.
        lane_version = rec.get("version")
        if (type(lane_version) is not int or lane_version < 1
                or rec.get("lane_id") != lane_id or rec.get("branch") != branch
                or rec.get("head_sha") != head_sha or rec.get("base_main_sha") != base
                or _normalize_paths(rec.get("paths")) != _normalize_paths(paths)):
            lane_version = None
        now = system_local_now().isoformat()
        entry = QueueEntry(
            queue_id=f"mq-{uuid.uuid4().hex[:8]}",
            lane_id=lane_id,
            branch=branch,
            head_sha=head_sha,
            base_main_sha=base,
            paths=_normalize_paths(paths),
            verify_ref=verify_ref,
            lane_version=lane_version,
            slot_owner=str(slot_owner or "").strip(),
            version=1,
            created_at=now,
            updated_at=now,
        )
        with self._file_lock():
            rows = self._read_rows()
            for row in rows:
                if row.get("lane_id") == lane_id and str(row.get("status")) not in QUEUE_TERMINAL_STATUSES:
                    raise MergeQueueConstraintError(
                        f"lane 已在队列中（非终态）: {lane_id} → {row.get('queue_id')} status={row.get('status')}"
                    )
            rows.append(entry.to_dict())
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event(
                {"event": "queue.enqueued", "queue_id": entry.queue_id, "lane_id": lane_id,
                 "ts": now, "snapshot": entry.to_dict()}
            )
        return entry.to_dict()

    def request_preflight(self, lane_id: str, *, expected_version: int, slot_owner: str = "") -> dict:
        """申请进入只读 preflight，不占 main 合并槽；同一队列项仍由 CAS 防重复。"""
        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)
            if str(entry.get("status")) != "queued":
                return {
                    "ok": False,
                    "reason_code": "not_queued",
                    "entry": entry,
                    "holder": self._holder_view(self._holder_row(rows)),
                    "detail": f"当前 status={entry.get('status')}（仅 queued 可申请）",
                }
            now = system_local_now().isoformat()
            entry["status"] = "preflight"
            entry["slot_acquired_at"] = ""
            if slot_owner:
                entry["slot_owner"] = str(slot_owner).strip()
            entry["version"] = self.version_of(entry) + 1
            entry["updated_at"] = now
            rows[idx] = entry
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event(
                {"event": "queue.preflight_started", "queue_id": entry.get("queue_id"),
                 "lane_id": lane_id, "ts": now, "version": entry["version"]}
            )
            return {"ok": True, "reason_code": "", "entry": entry, "holder": self._holder_view(self._holder_row(rows))}

    def run_preflight(self, lane_id: str, *, expected_version: int, main_head: str = "") -> dict:
        """执行四条机检并落账。全过 → ready_for_confirm（等人工确认）;
        任一不过 → failed（requeue 可重试）。paths 交叉以请求时点的队列快照为准。"""
        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)
            if str(entry.get("status")) != "preflight":
                raise MergeQueueConstraintError(
                    f"run_preflight 仅接受 preflight 态（当前 {entry.get('status')}）"
                )
            snapshot_entry = dict(entry)
            others, skipped_terminal_lanes = _split_others_by_lane_terminal(
                rows, entry, str(self._dir)
            )
        # ——锁外执行机检（含 git 子进程，不阻塞账本读写）——
        head = str(main_head or "").strip()
        probe: dict = {}
        if not head:
            probe = self.probe_main_head_detail()
            head = str(probe.get("head") or "")
        receipts = load_receipts(self.receipts_path)
        verify_layer = verify_layer_status(self.receipts_path)
        checks = [
            check_base_main_current(snapshot_entry, head, probe=probe or None),
            check_merge_tree_clean(self.repo_root, snapshot_entry, head),
            check_paths_disjoint(
                snapshot_entry, others, skipped_terminal_lanes=skipped_terminal_lanes
            ),
            check_verify_covers_base(snapshot_entry, receipts, layer=verify_layer),
        ]
        verdict = "pass" if all(c["verdict"] == "pass" for c in checks) else "fail"
        codes = [c["reason_code"] for c in checks if c["verdict"] == "fail"]

        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)  # 机检期间被并发改动则拒绝落账
            now = system_local_now().isoformat()
            entry["last_preflight"] = {
                "ts": now, "main_head": head, "verdict": verdict,
                "checks": checks, "reason_codes": codes,
            }
            if verdict == "pass":
                # S0 无执行器推进：全过即交还 slot，转 ready_for_confirm 等人工确认，
                # 让后续 lane 能进队列；确认入口是 request_merge（确认时重新抢槽）。
                entry["status"] = "ready_for_confirm"
                entry["slot_acquired_at"] = ""
                # 过期诊断字段必须清掉：留着会让读侧把「上次失败原因」当成当前事实。
                for _stale_key in (
                    "failure_class", "primary_check", "primary_reason",
                    "cascade_of", "evidence_hint", "next_retry_at",
                ):
                    entry.pop(_stale_key, None)
                entry["auto_retry_attempt"] = 0
                entry["needs_human"] = False
                event_name = "queue.preflight_passed"
            else:
                entry["status"] = "failed"
                entry["failure_reasons"] = codes
                diag = classify_failure(
                    {"last_preflight": entry["last_preflight"], "failure_reasons": codes}
                )
                entry["failure_class"] = diag["failure_class"]
                entry["primary_check"] = diag["primary_check"]
                entry["primary_reason"] = diag["primary_reason"]
                entry["cascade_of"] = diag["cascade_of"]
                entry["evidence_hint"] = diag["evidence_hint"]
                entry["auto_retry_attempt"] = int(entry.get("auto_retry_attempt") or 0)
                entry["close_reason"] = "preflight_failed"
                entry["slot_acquired_at"] = ""
                event_name = "queue.preflight_failed"
            entry["version"] = self.version_of(entry) + 1
            entry["updated_at"] = now
            rows[idx] = entry
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event(
                {"event": event_name, "queue_id": entry.get("queue_id"), "lane_id": lane_id,
                 "ts": now, "verdict": verdict, "reason_codes": codes,
                 "failure_class": entry.get("failure_class", ""), "version": entry["version"]}
            )
            return {
                "lane_id": lane_id,
                "queue_id": entry.get("queue_id"),
                "verdict": verdict,
                "status": entry["status"],
                "reason_codes": codes,
                "checks": checks,
                "verify_layer": verify_layer,
                "version": entry["version"],
            }

    def note_main_advanced(self, new_main_sha: str) -> list[dict]:
        """main 前进：仅把 queued 项标 stale 并保留在队列（不删、不直接判 failed）。幂等（同 sha 不重复标）。"""
        sha = str(new_main_sha or "").strip()
        if not sha:
            raise MergeQueueConstraintError("new_main_sha 必填")
        staled: list[dict] = []
        with self._file_lock():
            rows = self._read_rows()
            now = system_local_now().isoformat()
            touched = False
            for entry in rows:
                if str(entry.get("status")) != "queued":
                    continue
                reasons = list(entry.get("stale_reasons") or [])
                if entry.get("stale") and entry.get("stale_since_main") == sha and "main_advanced" in reasons:
                    continue  # 幂等
                if "main_advanced" not in reasons:
                    reasons.append("main_advanced")
                entry["stale"] = True
                entry["stale_reasons"] = reasons
                entry["stale_since_main"] = sha
                entry["version"] = self.version_of(entry) + 1
                entry["updated_at"] = now
                touched = True
                staled.append(dict(entry))
            if touched:
                self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
                for entry in staled:
                    self._append_event(
                        {"event": "queue.staled", "queue_id": entry.get("queue_id"),
                         "lane_id": entry.get("lane_id"), "ts": now, "since_main": sha}
                    )
        return staled

    def requeue(
        self,
        lane_id: str,
        *,
        expected_version: int,
        head_sha: str | None = None,
        base_main_sha: str | None = None,
        verify_ref: str | None = None,
        paths: list[str] | None = None,
    ) -> dict:
        """failed → queued（可顺带刷新 lane 快照字段）。aborted 是人工终态，重新入队请走 enqueue。"""
        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)
            if str(entry.get("status")) != "failed":
                raise MergeQueueConstraintError(
                    f"requeue 仅接受 failed 态（当前 {entry.get('status')}）"
                )
            refreshed = []
            if head_sha is not None and str(head_sha).strip():
                entry["head_sha"] = str(head_sha).strip()
                refreshed.append("head_sha")
            if base_main_sha is not None and str(base_main_sha).strip():
                entry["base_main_sha"] = str(base_main_sha).strip()
                refreshed.append("base_main_sha")
            if verify_ref is not None and str(verify_ref).strip():
                entry["verify_ref"] = str(verify_ref).strip()
                refreshed.append("verify_ref")
            if paths is not None:
                entry["paths"] = _normalize_paths(paths)
                refreshed.append("paths")
            now = system_local_now().isoformat()
            entry["status"] = "queued"
            if refreshed:
                entry["lane_version"] = None  # changed candidate needs a fresh Lane snapshot
            entry["stale"] = False
            entry["stale_reasons"] = []
            entry["stale_since_main"] = ""
            entry["failure_reasons"] = []
            entry["close_reason"] = ""
            entry["version"] = self.version_of(entry) + 1
            entry["updated_at"] = now
            rows[idx] = entry
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event(
                {"event": "queue.requeued", "queue_id": entry.get("queue_id"), "lane_id": lane_id,
                 "ts": now, "refreshed": refreshed, "version": entry["version"]}
            )
            return entry

    def refresh_baseline(
        self,
        lane_id: str,
        *,
        expected_version: int,
        lane_record: dict | None = None,
        expected_lane_version: int | None = None,
        expected_owner: str = "",
    ) -> dict:
        """ready_for_confirm → queued（同 queue_id）：main 前进后的受管恢复入口。

        身份来源硬约束：新 base 只取权威 main 探针；新 head/paths/verify_ref/lane_version
        只取已登记 Lane 快照。调用方不得提供任何身份字段——queue 不单独改 base、
        lane_version，也不伪造资格。历史预检与旧凭证保留为审计（last_preflight 保留、
        旧 verify_ref 记入 verify_ref_invalidated），但退回 queued 后不再具备合并资格，
        必须重新执行四条机检。探针未知时一律不改 base、不丢弃原预检。
        """
        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)
            status = str(entry.get("status") or "")
            if status == "merging":
                return {
                    "ok": False, "reason_code": "entry_holds_slot", "entry": entry,
                    "detail": "目标项正在 merging（持有全局合并槽），不得刷新基线。",
                }
            if status != "ready_for_confirm":
                return {
                    "ok": False, "reason_code": "not_ready_for_confirm", "entry": entry,
                    "detail": f"当前 status={status}（仅 ready_for_confirm 可刷新基线）",
                }
            rec = lane_record if isinstance(lane_record, dict) else {}
            if not rec or str(rec.get("lane_id") or "") != lane_id:
                return {
                    "ok": False, "reason_code": "lane_identity_conflict", "entry": entry,
                    "detail": "缺少已登记 Lane 快照或 lane_id 不匹配；身份不得由调用方提供。",
                }
            if str(rec.get("status") or "") in _LANE_TERMINAL_STATUSES:
                return {
                    "ok": False, "reason_code": "lane_terminal", "entry": entry,
                    "detail": "Lane 已终态，遗留队列项不能刷新基线。",
                }
            lane_version = rec.get("version")
            if type(lane_version) is not int or lane_version < 1:
                return {
                    "ok": False, "reason_code": "lane_version_unavailable", "entry": entry,
                    "detail": "已登记 Lane 快照缺有效版本号；按不可判定处理（fail-closed）。",
                }
            if expected_lane_version is not None and int(expected_lane_version) != lane_version:
                return {
                    "ok": False, "reason_code": "lane_version_conflict", "entry": entry,
                    "lane_version": lane_version,
                    "detail": (
                        f"Lane 版本已变（expected={expected_lane_version} "
                        f"current={lane_version}）；先在 Lane 侧确认后重试。"
                    ),
                }
            owner = str(rec.get("owner_session_id") or "")
            if expected_owner and owner != str(expected_owner).strip():
                return {
                    "ok": False, "reason_code": "lane_owner_conflict", "entry": entry,
                    "lane_owner_session_id": owner,
                    "detail": "Lane owner 与期望不一致；不得跨 owner 刷新基线。",
                }
            probe = self.probe_main_head_detail()
            new_base = str(probe.get("head") or "")
            if not new_base:
                return {
                    "ok": False, "reason_code": "main_head_unknown", "entry": entry,
                    "probe": probe,
                    "detail": (
                        "无法探测当前 main；不改 base、不丢弃原预检，只返回原因与重试入口。"
                    ),
                }
            lane_base = str(rec.get("base_main_sha") or "").strip()
            if lane_base != new_base:
                return {
                    "ok": False, "reason_code": "lane_base_not_aligned", "entry": entry,
                    "probe": probe, "lane_base_main_sha": lane_base,
                    "detail": (
                        "已登记 Lane 的 base 尚未对齐当前 main；先经受管 Lane 流程"
                        "（lane_update）对齐 base/head 并取得匹配凭证，再刷新队列基线。"
                        "queue 不单独改 base。"
                    ),
                }
            new_head = str(rec.get("head_sha") or "").strip()
            if not new_head:
                return {
                    "ok": False, "reason_code": "lane_head_missing", "entry": entry,
                    "probe": probe,
                    "detail": "已登记 Lane 快照缺 head_sha；无法绑定候选，按不可判定处理。",
                }
            old_base = str(entry.get("base_main_sha") or "").strip()
            old_head = str(entry.get("head_sha") or "").strip()
            if old_base == new_base and old_head == new_head:
                return {
                    "ok": True, "reason_code": "baseline_unchanged", "entry": entry,
                    "probe": probe, "baseline_changed": False,
                    "detail": "基线未变，无需刷新；队列项保持 ready_for_confirm（未重跑预检）。",
                }
            now = system_local_now().isoformat()
            old_ref = str(entry.get("verify_ref") or "").strip()
            new_ref = str(rec.get("verify_ref") or "").strip()
            history = list(entry.get("baseline_refresh_history") or [])
            history.append({
                "ts": now, "old_base": old_base, "old_head": old_head,
                "new_base": new_base, "new_head": new_head,
                "old_verify_ref": old_ref, "new_verify_ref": new_ref,
                "old_lane_version": entry.get("lane_version"),
                "new_lane_version": lane_version,
            })
            entry["baseline_refresh_history"] = history
            if old_ref:
                entry["verify_ref_invalidated"] = {
                    "ref": old_ref, "reason": "baseline_changed", "ts": now,
                    "old_base": old_base, "old_head": old_head,
                }
            entry["base_main_sha"] = new_base
            entry["head_sha"] = new_head
            entry["verify_ref"] = new_ref
            entry["paths"] = _normalize_paths(rec.get("paths") or entry.get("paths") or [])
            entry["lane_version"] = lane_version
            entry["status"] = "queued"
            entry["stale"] = False
            entry["stale_reasons"] = []
            entry["stale_since_main"] = ""
            entry["failure_reasons"] = []
            entry["close_reason"] = ""
            for _stale_key in (
                "failure_class", "primary_check", "primary_reason",
                "cascade_of", "evidence_hint", "next_retry_at",
            ):
                entry.pop(_stale_key, None)
            entry["last_preflight_superseded"] = {
                "ts": now, "reason": "baseline_refreshed",
                "note": "历史预检仅供审计，不再具备合并资格；须重新执行四条机检。",
            }
            entry["version"] = self.version_of(entry) + 1
            entry["updated_at"] = now
            rows[idx] = entry
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event({
                "event": "queue.baseline_refreshed", "queue_id": entry.get("queue_id"),
                "lane_id": lane_id, "ts": now, "old_base": old_base, "old_head": old_head,
                "new_base": new_base, "new_head": new_head,
                "invalidated_verify_ref": old_ref, "version": entry["version"],
            })
            return {
                "ok": True, "reason_code": "baseline_refreshed", "entry": entry,
                "probe": probe, "baseline_changed": True,
                "invalidated_verify_ref": old_ref,
                "next_action": (
                    "lane_queue_submit（对已排队项重新执行四条机检）→ 通过后 "
                    "lane_queue_confirm action=confirm"
                ),
                "detail": "已退回 queued（同 queue_id）；旧预检与旧凭证仅作历史引用。",
            }

    def request_merge(self, lane_id: str, *, expected_version: int, slot_owner: str = "") -> dict:
        """人工确认合并入口：ready_for_confirm → merging（重新抢全局串行槽）。

        S0 阶段只推进队列状态，不执行任何 git 操作。抢槽失败时保持 ready_for_confirm
        并返回 merge_slot_busy，不降级、不丢项（人可稍后重试）。
        """
        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)
            if str(entry.get("status")) != "ready_for_confirm":
                return {
                    "ok": False,
                    "reason_code": "not_ready_for_confirm",
                    "entry": entry,
                    "holder": self._holder_view(self._holder_row(rows)),
                    "detail": (
                        f"当前 status={entry.get('status')}"
                        "（仅 ready_for_confirm 可确认合并）"
                    ),
                }
            holder = self._holder_row(rows)
            if holder is not None:
                return {
                    "ok": False,
                    "reason_code": "merge_slot_busy",
                    "entry": entry,
                    "holder": self._holder_view(holder),
                    "detail": "全局串行：已有队列项处于 merging",
                }
            # Parallel preflight is only a snapshot. Never acquire the actual
            # merge slot on an obsolete or unproven main baseline. The Host
            # still rechecks the real main/ref under its protected merge gate.
            probe = self.probe_main_head_detail()
            current_main = str(probe.get("head") or "")
            if not current_main:
                return {
                    "ok": False, "reason_code": "main_head_unknown",
                    "entry": entry, "holder": None, "probe": probe,
                    "detail": "无法探测当前 main；检查仓库路径或 Git 错误，保留原预检和队列版本。",
                }
            preflight = entry.get("last_preflight") or {}
            if (preflight.get("verdict") != "pass"
                    or preflight.get("main_head") != current_main
                    or entry.get("base_main_sha") != current_main
                    or entry.get("stale")):
                return {
                    "ok": False, "reason_code": "preflight_baseline_changed",
                    "entry": entry, "holder": None,
                    "detail": (
                        "当前 main 与通过的预检基线不一致；恢复入口: "
                        "lane_queue_confirm action=refresh_baseline（先把 Lane 对齐到"
                        "当前 main 并取得匹配凭证）→ lane_queue_submit 重新机检 → "
                        "lane_queue_confirm action=confirm。"
                    ),
                    "next_action": "lane_queue_confirm action=refresh_baseline",
                }
            if _read_lane_statuses(str(self._dir)).get(lane_id) in _LANE_TERMINAL_STATUSES:
                return {
                    "ok": False, "reason_code": "lane_terminal",
                    "entry": entry, "holder": None,
                    "detail": "Lane 已终态，遗留队列项不能取得合并槽。",
                }
            now = system_local_now().isoformat()
            entry["status"] = "merging"
            entry["slot_acquired_at"] = now
            if slot_owner:
                entry["slot_owner"] = str(slot_owner).strip()
            entry["version"] = self.version_of(entry) + 1
            entry["updated_at"] = now
            rows[idx] = entry
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event(
                {"event": "queue.merge_confirmed", "queue_id": entry.get("queue_id"),
                 "lane_id": lane_id, "ts": now, "version": entry["version"]}
            )
            return {"ok": True, "reason_code": "", "entry": entry,
                    "holder": self._holder_view(entry)}

    def mark_merged(
        self, lane_id: str, *, expected_version: int, merge_commit: str = ""
    ) -> dict:
        """人工登记合并完成：merging → merged，释放 slot。

        登记前必须证明 merge_commit 真实落在 refs/heads/main 上且包含 lane 候选
        head_sha（P0-3：detached HEAD 上 merge --ff-only 只移动 HEAD，不代表 main
        已前进）；无法证明时 fail-closed 拒绝且零写入。
        """
        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)
            if str(entry.get("status")) != "merging":
                raise MergeQueueConstraintError(
                    f"mark_merged 仅接受 merging 态（当前 {entry.get('status')}）"
                )
            proof = verify_merge_lands_on_main(
                self.repo_root,
                head_sha=str(entry.get("head_sha") or ""),
                merge_commit=merge_commit,
                main_ref=self.main_ref,
            )
            if not proof.get("ok"):
                raise MergeQueueProofError(proof)
            now = system_local_now().isoformat()
            entry["status"] = "merged"
            entry["slot_acquired_at"] = ""
            entry["close_reason"] = "merged"
            entry["merge_commit"] = str(merge_commit or "").strip().lower()
            # 已通过真实 main 核验的 merge 结果（P0-3）。
            entry["merge_commit_source"] = "verified_on_main"
            entry["version"] = self.version_of(entry) + 1
            entry["updated_at"] = now
            rows[idx] = entry
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event(
                {"event": "queue.merged", "queue_id": entry.get("queue_id"), "lane_id": lane_id,
                 "ts": now, "merge_commit": entry["merge_commit"], "version": entry["version"]}
            )
            return entry

    def abort(self, lane_id: str, *, expected_version: int, reason: str) -> dict:
        """人工中止（queued/preflight/ready_for_confirm/merging → aborted），释放 slot。终态需要非空 reason（可归因）。"""
        reason = str(reason or "").strip()
        if not reason:
            raise MergeQueueConstraintError("abort 必须提供非空 reason（终态可归因）")
        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)
            if str(entry.get("status")) in QUEUE_TERMINAL_STATUSES:
                raise MergeQueueConstraintError(f"终态不可逆: {entry.get('status')} → aborted")
            now = system_local_now().isoformat()
            entry["status"] = "aborted"
            entry["close_reason"] = reason
            entry["slot_acquired_at"] = ""
            entry["version"] = self.version_of(entry) + 1
            entry["updated_at"] = now
            rows[idx] = entry
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event(
                {"event": "queue.aborted", "queue_id": entry.get("queue_id"), "lane_id": lane_id,
                 "ts": now, "reason": reason, "version": entry["version"]}
            )
            return entry

    def enter_merging(self, lane_id: str, *, expected_version: int) -> dict:
        """Legacy executor hook: use the same verified, exclusive merge admission."""
        result = self.request_merge(lane_id, expected_version=expected_version)
        if not result.get("ok"):
            raise MergeQueueConstraintError(str(result.get("reason_code") or "merge_admission_failed"))
        return result["entry"]

    def complete_merged(self, lane_id: str, *, expected_version: int, merge_sha: str) -> dict:
        """merging → merged（P2b 执行器在真实 merge 后回写；merge_sha 必填以便一步 revert）。

        与 mark_merged 同一道真实 main 核验（P0-3）：merge_sha 必须已在
        refs/heads/main 上且包含 lane 候选 head_sha，否则拒绝且零写入。
        """
        merge_sha = str(merge_sha or "").strip()
        if not merge_sha:
            raise MergeQueueConstraintError("complete_merged 必须提供 merge_sha（可归因/可 revert）")
        with self._file_lock():
            rows = self._read_rows()
            idx = self._find_index(rows, lane_id)
            entry = rows[idx]
            self._assert_version(entry, expected_version)
            if str(entry.get("status")) != "merging":
                raise MergeQueueConstraintError(
                    f"complete_merged 仅接受 merging 态（当前 {entry.get('status')}）"
                )
            proof = verify_merge_lands_on_main(
                self.repo_root,
                head_sha=str(entry.get("head_sha") or ""),
                merge_commit=merge_sha,
                main_ref=self.main_ref,
            )
            if not proof.get("ok"):
                raise MergeQueueProofError(proof)
            now = system_local_now().isoformat()
            entry["status"] = "merged"
            entry["close_reason"] = f"merged as {merge_sha[:12]}"
            entry["slot_acquired_at"] = ""
            entry["version"] = self.version_of(entry) + 1
            entry["updated_at"] = now
            rows[idx] = entry
            self._atomic_rewrite([json.dumps(r, ensure_ascii=False) for r in rows])
            self._append_event(
                {"event": "queue.merged", "queue_id": entry.get("queue_id"), "lane_id": lane_id,
                 "ts": now, "merge_sha": merge_sha, "version": entry["version"]}
            )
            return entry

    # ---------------- 读取（零写副作用） ----------------

    @staticmethod
    def version_of(entry: dict) -> int:
        raw = (entry or {}).get("version", 1)
        try:
            return max(1, int(raw))
        except (TypeError, ValueError):
            return 1

    def probe_main_head(self) -> str:
        """探测当前 main head（git rev-parse）。失败返回空串（fail-closed 交给机检判定）。"""
        return str(self.probe_main_head_detail().get("head") or "")

    def probe_main_head_detail(self) -> dict:
        """同 probe_main_head，但保留 rc/stderr 供分诊区分配置错与临时失败（R1-b）。"""
        rc, out, err = _git(self.repo_root, "rev-parse", self.main_ref)
        return {
            "head": out.strip() if rc == 0 else "",
            "rc": rc,
            "stderr_tail": (err or "").strip()[:200],
            "command": f"git rev-parse {self.main_ref}",
        }

    def get(self, lane_id: str) -> dict | None:
        if not self._state_path.exists():
            return None
        malformed: list[int] = []
        hit: dict | None = None
        with self._state_path.open("r", encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, start=1):
                raw = line.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    malformed.append(line_no)
                    continue
                if entry.get("lane_id") == lane_id:
                    # 取最后一条：enqueue 允许终态后重新入队（abort→re-enqueue），
                    # 首个匹配是已死条目，会让 get() 与 _find_index 语义分叉。
                    hit = entry
        # 与 list() 同口径：存在损坏行即 fail-closed，不因「已命中」而放过。
        if malformed:
            raise self._corruption_error(malformed, f"读取 lane {lane_id}")
        return hit

    def list(
        self,
        statuses: tuple[str, ...] | list[str] | None = None,
        *,
        include_terminal: bool = False,
    ) -> list[dict]:
        """列出队列项；默认隐藏终态。损坏记录 fail-closed。按入队时间升序（队列语义）。"""
        if not self._state_path.exists():
            return []
        wanted = set(statuses) if statuses else None
        out: list[dict] = []
        malformed: list[int] = []
        with self._state_path.open("r", encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, start=1):
                raw = line.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    malformed.append(line_no)
                    continue
                status = str(entry.get("status") or "")
                if wanted is not None and status not in wanted:
                    continue
                if wanted is None and not include_terminal and status in QUEUE_TERMINAL_STATUSES:
                    continue
                out.append(entry)
        if malformed:
            raise self._corruption_error(malformed, "列表读取")
        out.sort(key=lambda e: (str(e.get("created_at") or ""), str(e.get("queue_id") or "")))
        return out

    @staticmethod
    def _holder_row(rows: list[dict]) -> dict | None:
        for row in rows:
            # During a rolling upgrade, an old preflight may still own the
            # legacy slot. Do not discard that positive ownership evidence.
            if (str(row.get("status")) in SLOT_STATUSES
                    or (row.get("status") == "preflight" and row.get("slot_acquired_at") != "")):
                return row
        return None

    @classmethod
    def _holder_view(cls, row: dict | None) -> dict | None:
        if row is None:
            return None
        return {
            "queue_id": row.get("queue_id"),
            "lane_id": row.get("lane_id"),
            "branch": row.get("branch"),
            "status": row.get("status"),
            "slot_acquired_at": row.get("slot_acquired_at"),
            "slot_owner": row.get("slot_owner"),
        }

    def slot_holder(self) -> dict | None:
        """当前 slot 持有者视图（由 state 文件推导，无第二份存储）。"""
        return self._holder_view(self._holder_row(self.list(include_terminal=True)))

    def snapshot(self, *, include_terminal: bool = True) -> dict:
        """队列快照: 在途项 + slot 持有者 + 计数（只读）。"""
        entries = self.list(include_terminal=include_terminal)
        counts: dict[str, int] = {}
        for row in entries:
            status = str(row.get("status") or "unknown")
            counts[status] = counts.get(status, 0) + 1
        return {
            "generated_at": system_local_now().isoformat(),
            "entries": entries,
            "slot": self.slot_holder(),
            "counts": counts,
        }

    # ---------------- 内部 ----------------

    def _assert_version(self, entry: dict, expected_version: int) -> None:
        current = self.version_of(entry)
        if current != int(expected_version):
            raise MergeQueueVersionConflictError(
                lane_id=str(entry.get("lane_id") or ""),
                expected=int(expected_version),
                current=current,
            )

    @staticmethod
    def _find_index(rows: list[dict], lane_id: str) -> int:
        # 取最后一条匹配：enqueue 允许在上一项终态后重新入队（abort→re-enqueue），
        # 若返回首个匹配，旧终态行会遮蔽新行，get()/confirm 会作用在已死条目上。
        for idx in range(len(rows) - 1, -1, -1):
            if rows[idx].get("lane_id") == lane_id:
                return idx
        raise MergeQueueConstraintError(f"队列项不存在: {lane_id}")

    def _read_rows(self) -> list[dict]:
        if not self._state_path.exists():
            return []
        rows: list[dict] = []
        malformed: list[int] = []
        with self._state_path.open("r", encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, start=1):
                raw = line.strip()
                if not raw:
                    continue
                try:
                    rows.append(json.loads(raw))
                except json.JSONDecodeError:
                    malformed.append(line_no)
        if malformed:
            raise self._corruption_error(malformed, "写入前读取")
        return rows

    def _append_event(self, event: dict) -> None:
        """只追加审计历史; 写失败只告警不吞主写结果（与 lane.py 同口径，见模块 docstring 一致性依据）。"""
        try:
            with self._event_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except OSError:
            logger.warning("merge_queue 事件写入失败（state 已提交）: %s", self._event_path, exc_info=True)

    def _corruption_error(self, lines: list[int], reason: str) -> MergeQueueCorruptionError:
        shown = ",".join(str(n) for n in lines[:8])
        suffix = "..." if len(lines) > 8 else ""
        return MergeQueueCorruptionError(
            f"merge_queue 存储损坏: {self._state_path} 存在不可解析 JSONL 行 {shown}{suffix}（{reason}）"
        )

    def _atomic_rewrite(self, lines: list[str]) -> None:
        tmp = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as fh:
                if lines:
                    fh.write("\n".join(lines) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self._state_path)
            dir_fd: int | None = None
            try:
                flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                dir_fd = os.open(self._dir, flags)
                os.fsync(dir_fd)
            except OSError:
                logger.warning("merge_queue 目录 fsync 失败（写入已完成）: %s", self._dir, exc_info=True)
            finally:
                if dir_fd is not None:
                    os.close(dir_fd)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                logger.debug("merge_queue 临时文件清理失败: %s", tmp, exc_info=True)

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        """Cross-process queue CAS/slot lock; unavailable means no mutation."""
        lock_path = self._state_path.with_suffix(self._state_path.suffix + ".lock")
        try:
            import fcntl
        except ImportError as exc:
            raise OSError("merge queue requires a cross-process lock") from exc

        lock_file = None
        try:
            lock_file = lock_path.open("a", encoding="utf-8")
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            if lock_file is not None:
                lock_file.close()
            raise OSError(f"merge queue lock unavailable: {lock_path}") from exc

        try:
            yield
        finally:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                logger.warning("merge_queue 存储解锁失败: %s", lock_path, exc_info=True)
            finally:
                lock_file.close()


# ---------------- S0 合并建议卡（只读，仅建议不执行） ----------------


def _advice_order_key(card: dict) -> tuple:
    return (
        0 if card["_disjoint"] else 1,
        len(card.get("conflicts") or []),
        str(card.get("created_at") or ""),
        str(card.get("queue_id") or ""),
    )


def build_merge_advice(store: MergeQueueStore, *, main_head: str = "") -> dict:
    """S0 合并建议卡（DESIGN §4.4.1 / §5 D2）。纯只读: 不改账本、不执行 merge。

    排序规则: 无冲突且 paths 与其他在途项不相交者优先，有交叉者后置;
    组内按冲突面升序、入队时间升序。suggested_order 从 1 起，仅建议不执行。
    """
    entries = store.list(include_terminal=False)
    head = str(main_head or "").strip() or store.probe_main_head()
    receipts = load_receipts(store.receipts_path)

    cards: list[dict] = []
    for entry in entries:
        conflicts, available = merge_tree_conflicts(
            store.repo_root, head, str(entry.get("head_sha") or "")
        )
        needs_reverify: list[str] = []
        if not head:
            needs_reverify.append("main_head_unknown")
        elif str(entry.get("base_main_sha") or "") != head:
            needs_reverify.append("base_stale")
        if not available:
            needs_reverify.append("merge_tree_unavailable")
        vcheck = check_verify_covers_base(entry, receipts)
        if vcheck["verdict"] == "fail":
            needs_reverify.append(vcheck["reason_code"])
        overlaps_with = [
            str(other.get("lane_id"))
            for other in entries
            if other is not entry
            and overlapping_paths(
                [str(p) for p in entry.get("paths") or []],
                [str(p) for p in other.get("paths") or []],
            )
        ]
        cards.append(
            {
                "lane_id": entry.get("lane_id"),
                "queue_id": entry.get("queue_id"),
                "branch": entry.get("branch"),
                "status": entry.get("status"),
                "head_sha": entry.get("head_sha"),
                "base_main_sha": entry.get("base_main_sha"),
                "paths": list(entry.get("paths") or []),
                "conflicts": conflicts,
                "needs_reverify": needs_reverify,
                "overlaps_with": sorted(overlaps_with),
                # S0 无 merge commit，按 §4.4 临界区政策预判（不把未知当 false）
                "revertible": True,
                "revert_blocker": "predicted_from_no_ff_policy",
                "created_at": entry.get("created_at"),
                "_disjoint": bool(available) and not conflicts and not overlaps_with,
            }
        )

    cards.sort(key=_advice_order_key)
    reason_codes: set[str] = set()
    for pos, card in enumerate(cards, start=1):
        card["suggested_order"] = pos
        for code in card["needs_reverify"]:
            reason_codes.add(f"{card['lane_id']}:{code}")
        if card["overlaps_with"]:
            reason_codes.add(f"{card['lane_id']}:paths_overlap")
        del card["_disjoint"]

    result = {
        "generated_at": system_local_now().isoformat(),
        "main_head": head,
        "lanes": cards,
        "reason_codes": sorted(reason_codes),
    }
    # EVO-20261106-fead950b: 多 lane 并行时固化「合并后统一一次 push 审查」路线
    # 提示——各 lane 独立整树审查会互相 stale（资格绑定产物指纹），且成本翻倍。
    if len(cards) > 1:
        result["push_review_route_hint"] = (
            "多 lane 收敛建议: 各 lane 依次 merge --no-ff 入本地 main 后，"
            "对合流结果做一次整树 push 审查、一次 push；"
            "不要按 lane 逐个审查推送（先过审的资格会被后合并内容作废）。"
        )
    return result


# ---------------- 自动化开关（S0 显式不执行） ----------------


def auto_merge_enabled(config: object = None) -> bool:
    """lane_auto_merge 开关（默认 false）；由调用方显式注入，本模块不直接读环境。

    设计 §11.1: 配置默认关; "实现了自动" ≠ "默认自动"。本开关现阶段只影响回执文案，
    不解锁任何 merge 执行（见 attempt_auto_merge）。
    不直接用 os.environ 是本仓库 runtime_env_access_gate 的单向棘轮要求（新增直接环境
    访问须显式审查 baseline），也避免"队列认为开了、机检认为关"的两处口径。
    """
    if config is None:
        return False
    return bool(getattr(config, "auto_merge", False))


def automation_status(config: object = None) -> dict:
    """当前自动化档位（供 Board/工具回执展示）。"""
    return {
        "level": "S0",
        "lane_auto_merge": auto_merge_enabled(config),
        "executor": "not_implemented",
        "note": "S0 仅产出合并建议卡（build_merge_advice）; S1/S2 执行器属 P2b。",
    }


def attempt_auto_merge(config: object = None, *_args: object, **_kwargs: object) -> None:
    """显式未实现闸: S0 阶段任何自动合并请求都抛错，绝不执行 git merge/push。"""
    raise MergeNotSupportedError(
        "S0 阶段不执行 git merge/push（lane_auto_merge="
        f"{auto_merge_enabled(config)}）; 自动执行属 P2b 未交付。合并建议见 build_merge_advice。"
    )

