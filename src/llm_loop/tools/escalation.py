"""提权闭环 EscalationStore（用户需求 2026-09-23 + EVO-20260923-c58a0bb1 配套）.

灾难性安全硬阻断（CatastrophicGuard / FR-SAFE-01）保持程序级 fail-closed，
但**确属必要**的被阻断操作新增人工提权通道，形成闭环:

    AI: escalation_request(command, justification)
      → 写 pending 请求（先验证该命令确实会被硬阻断，防通道滥用）
    Web 面板: 弹窗展示命令原文 + 理由 → 人工 批准/拒绝
      → decide() 落决定；批准时铸造一次性令牌（TTL 默认 10 分钟）
    AI: escalation_wait(request_id) 轮询等待决定（无需用户手动转述）
      → 批准 → 返回令牌；拒绝 → 返回理由
    AI: execute_command(command, escalation_token=<令牌>)
      → registry 灾难层 consume() 校验（令牌绑定工具名 + 命令 SHA256，
        单次使用、过期即废）→ 通过则放行本次，并落审计事件

边界纪律（与 T5a 一致）:
- 提权只绕过**灾难性硬阻断**这一层；EXEC_MODE 分级、共享服务控制权
  （managed_service_guard）等独立边界不受令牌影响，仍按各自规则裁决。
- 令牌不可移植: 绑定批准时的精确命令文本（SHA256），改一个字符即废。
- 全量审计: 创建/决定/消耗/过期均追加 escalation_log.jsonl。

并发: 文件级 flock + 进程内 threading.Lock 双保险（web 线程与引擎线程
可能同进程也可能跨进程，flock 覆盖跨进程，threading.Lock 覆盖同进程
同文件描述符语义差异）。原子写: 临时文件 + os.replace。
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from llm_loop.core.run_context import (
    current_run_generation,
    current_session_id,
    current_workspace_root,
)
from llm_loop.runtime.git_anchor import with_git_anchor
from llm_loop.timekeeping import system_local_now

logger = logging.getLogger(__name__)

_PROC_LOCK = threading.Lock()

# failed（EVO-20261127-dd37be50）：verify_receipt 类申请在浏览器人工批准时被 Host
# 判定签发材料不可成立的终态——未签发任何凭证，不可再审批，不进待审队列。
_STATUS_FLOW = {"pending", "approved", "denied", "consumed", "expired", "failed"}


class IssueVerifyError(ValueError):
    """签发回调判定该申请的签发材料不可成立（终态 failed；未授予任何授权）.

    Host 的 ``HostVerifyError`` 继承本类（host_verify_issuer 反向依赖本模块，
    故基类定义在此处）。只有本类异常把申请转为终态 failed——同一申请重批必然
    再败，留在 pending 只会造成「面板仍列为待审、AI 只能等到 pending」的僵尸项。
    其它异常（OSError 等瞬时/环境错误）不在此列：照旧上抛，申请保持 pending。
    """


ISSUE_FAILED_REASON_PREFIX = "host_verify_issue_failed"
# Host 在人工批准时给出的原因码（HostVerifyError）→ 给人看的说明。单一来源：wait 工具与
# 审批路由共用；前端历史区另有一份同义镜像（webui EscalationReviewValidity.tsx）。
ISSUE_FAIL_REASON_HINTS = {
    "review_not_host_owned_or_expired": (
        "独立审查已超过有效期（自审查发起起 60 分钟），或不属于当前 Host 进程（服务可能已重启）"
    ),
    "lane_not_verifying": "lane 已不在 verifying/merging 状态",
    "lane_changed_after_review": "审查之后 lane 的 base/head/分支/工作树已变化",
    "lane_base_or_head_stale": "main 已前进，或 lane 的 base/head 与审查时不一致（需先基于当前 main 更新 lane）",
    # EVO-20261125-ae85e805（D）：区分「main 已前进」与「base 不在 main 历史上」。
    "lane_base_stale_main_advanced": "main 已前进：lane 的 base 是旧 main（main 祖先）；需先把 lane 对齐到当前 main 并更新 head 再审",
    "lane_base_not_on_main": "lane 的 base 不在 main 历史上（疑似叠在未合入分支）：base 应为 main，待被叠分支合入后重新登记再审",
    "lane_base_relation_unknown": "无法判定 lane base 与 main 的关系（git 不可用）：先核对 base 与当前 main",
    "independent_review_obligation_unsettled": (
        "同一精确候选在审查义务账本中仍有未结清的阻断性义务（REVISE/进行中/未知/不可用）；"
        "后续 PASS 不会自动覆盖旧义务，须先按现行独立审查规则处理"
    ),
    "witness_expired_or_not_yet_valid": "见证信封已过期或尚未生效（不超过 900 秒）；须由运营者重新见证后再发起",
    "witness_process_changed": "发起本卡的审批进程已更换（服务已重启）；须在新进程重新见证并发起新卡",
}
ISSUE_FAIL_REASON_DEFAULT_HINT = "Host 判定该申请的签发材料不可成立"


def _now() -> str:
    return system_local_now().isoformat()


# 2026-10-25 红队补洞（P0-5）：审批状态文件曾可被 agent 直接改写（data/audit 在
# 工作区内），agent 自己把 status 改成 approved 即绕过人工审批。签名密钥只存在
# 服务进程内存里，不落盘、不进子进程环境；重启后旧记录因签名不符被忽略，
# 未决请求需重新发起（fail-closed，人工审批本来就是短时交互）。
_STATE_SIGNING_KEY = secrets.token_bytes(32)


def _record_mac(rec: dict) -> str:
    payload = {k: v for k, v in rec.items() if k != "sig"}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(_STATE_SIGNING_KEY, raw, hashlib.sha256).hexdigest()


# R1（M1.1 复审）: 派生失效标记常量——只允许存在于内存视图，不允许进入持久层。
_UNVERIFIED_FLAG = "_sig_unverified"

# ── 跨进程 verify-receipt 审批：Web 可信发起新卡（见证桥）────────────────────────
# 背景（Owner 2026-12-07 批准设计 v1）：签名密钥每进程随机（P0-5），CLI 进程发起的
# verify_receipt 申请在 Web 审批进程恒为「他进程签名」，面板永远无法审批；审查证明
# 又是进程内的（runner.review_terminal_current：never a disk-replayed PASS）。两道
# 防线都不放宽、旧卡不改签名：由 **Web 审批进程自身** 在下列事实全部成立时签发一张
# **新的** 本进程卡（request_kind=verify_receipt_witness）：
#   ① 既有独立 Host 见证信任根（与 R9 恢复同一信任根）对精确来源签发的短时信封有效；
#   ② 信封绑定逐项等于 来源卡磁盘字节摘要 + Lane 账本 + 实时 git 事实；
#   ③ 同一精确候选在审查义务账本中没有未结清的阻断性义务（R6，只用于拒绝方向）。
# 信封的签发端属 Host 安装变更，不在本模块；本模块只核验、只消费，不含任何密钥。
# data/audit 下的任何字节（来源卡、义务账本）都不单独构成 PASS 证明。
WITNESS_KIND = "verify_receipt_witness"
WITNESS_ENVELOPE_TYPE = "lfl-verify-receipt-resume-v1"
WITNESS_REPO = "deyi2026/llm-first-loop"
WITNESS_SCOPE = "local_merge"  # 见证只覆盖本地合并资格，永不覆盖发布
WITNESS_MAX_TTL_S = 900
WITNESS_MAX_BYTES = 64 * 1024
WITNESS_TRUST_ROOT = Path("/Library/Application Support/LFL-HostIssuer")
WITNESS_RECEIPTS_UID = 462
WITNESS_TRUST_UID = 0
WITNESS_ORIGINATOR = "web_host_witness"
WITNESS_NAME_RE = re.compile(r"verify-receipt-resume-[0-9a-f]{16}-[0-9a-f]{32}\.json\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_SHA1_RE = re.compile(r"[0-9a-f]{40}\Z")
_WITNESS_DIFF_LIMIT = 4_000_000
_WITNESS_BLOCKING_STATES = frozenset(
    {"revise_or_fail", "in_flight", "unknown_after_restart", "unavailable"}
)
_WITNESS_PAYLOAD_KEYS = frozenset({
    "type", "repo", "lane_id", "base_sha", "head_sha", "branch", "worktree", "child_id",
    "review_sha256", "reviewer_model", "owner_session_id", "goal_id", "scope",
    "source_request_id", "source_record_sha256", "frozen_diff_sha256",
    "target_process_nonce", "checked_at", "expires_at",
})
# 仅内存：重启即换——旧进程签发的信封对新进程无效，需重新见证。
_WITNESS_PROCESS_NONCE = secrets.token_hex(16)
_WITNESS_PROCESS_STARTED_AT = time.time()
_WITNESS_GIT_ENV = {
    "PATH": "/usr/bin:/bin", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0",
    "GIT_NO_REPLACE_OBJECTS": "1",
}


def _witness_git_env() -> dict[str, str]:
    """Witness git env with the root-owned git 2.98 anchor prepended to PATH."""
    env = dict(_WITNESS_GIT_ENV)
    env["PATH"] = with_git_anchor(env["PATH"])
    return env
# 见证补扫（EscalationStore.scan_witness_requests；Web 宿主既有恢复 tick 是唯一生产入口）：
# 单次最多处理的外进程来源卡数、同一来源卡两次评估的最小间隔、待见证请求文件所在目录名。
# 请求文件是**未签名**的运营者提示（同用户可改写），不参与任何判定；节流表仅存内存。
WITNESS_SCAN_LIMIT = 8
WITNESS_SCAN_REFRESH_S = 60.0
WITNESS_REQUEST_DIRNAME = "verify_receipt_witness_requests"
_WITNESS_SCAN_ATTEMPTS: dict[str, tuple[float, bool]] = {}  # 来源卡 id → (上次评估时刻 monotonic, 是否已发布)
_WITNESS_SCAN_LOGGED: dict[str, str] = {}  # 来源卡 id → 上次已记录的拒绝原因（日志去重）

# ── 扩展见证：CLI 发起的普通提权申请（command / host_grant）跨进程验签桥 ──────────
# P0-1 第二步（用户选定「Host 见证扩展」）：签名密钥仍每进程随机，旧卡不改签名、
# 不放宽他进程卡验签；既有独立 Host 见证信任根新增一种信封类型，只对精确来源卡
# （磁盘字节摘要）+ 命令绑定签短时信封。Web 审批进程逐项复核后由本进程另发一张
# 同 request_kind 的新卡 → 进入既有待审队列/弹窗，人工批准与令牌只在本进程铸造。
ESCALATION_WITNESS_ENVELOPE_TYPE = "lfl-escalation-witness-v1"
ESCALATION_WITNESS_SCOPE = "pending_escalation"
ESCALATION_WITNESS_KINDS = frozenset({"command", "host_grant"})
ESCALATION_WITNESS_ORIGINATOR = WITNESS_ORIGINATOR
ESCALATION_WITNESS_NAME_RE = re.compile(r"escalation-witness-[0-9a-f]{16}-[0-9a-f]{32}\.json\Z")
ESCALATION_WITNESS_REQUEST_DIRNAME = "escalation_witness_requests"
_ESCALATION_WITNESS_PAYLOAD_KEYS = frozenset({
    "type", "repo", "scope", "request_kind", "tool_name",
    "source_request_id", "source_record_sha256",
    "command_sha256", "command_len", "session_id",
    "origin_goal_id", "origin_goal_generation", "origin_workspace",
    "host_request_sha256", "target_process_nonce", "checked_at", "expires_at",
})
_ESCALATION_WITNESS_SCAN_ATTEMPTS: dict[str, tuple[float, bool]] = {}
_ESCALATION_WITNESS_SCAN_LOGGED: dict[str, str] = {}


class WitnessError(IssueVerifyError):
    """见证桥拒绝（有界 reason_code；消息不含签名、密钥或账本原文）。

    继承 IssueVerifyError：人工批准时复核失败 → decide 在同锁内把申请落为终态
    failed（与 verify_receipt 既有语义一致）；发起阶段抛出则零副作用。
    """

    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


def witness_canonical(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def witness_value_digest(value: Mapping[str, Any]) -> str:
    """规范 JSON 摘要（来源记录、嵌套 host_request 共用同一字节口径）。"""
    return hashlib.sha256(witness_canonical(value)).hexdigest()


def witness_record_digest(record: Mapping[str, Any]) -> str:
    """来源卡在磁盘上的规范摘要（含其原签名，不含任何派生标记）；信封绑定它。"""
    return witness_value_digest(record)


def witness_envelope_name(source_record_sha256: str, target_nonce: str) -> str:
    return f"verify-receipt-resume-{source_record_sha256[:16]}-{target_nonce}.json"


def escalation_witness_name(source_record_sha256: str, target_nonce: str) -> str:
    return f"escalation-witness-{source_record_sha256[:16]}-{target_nonce}.json"


def _verify_witness_envelope_header(
    raw: bytes, *, public_key_pem: bytes, payload_keys: frozenset[str],
    envelope_type: str, target_nonce: str, not_before: float, now_epoch: float,
) -> dict:
    """见证信封共用核验：格式/key_id/Ed25519/类型/仓库/≤900 秒时效/目标进程 nonce。"""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:  # pragma: no cover - 依赖缺失按不可用拒绝
        raise WitnessError("witness_crypto_unavailable") from exc
    if not isinstance(raw, bytes) or not 0 < len(raw) <= WITNESS_MAX_BYTES:
        raise WitnessError("witness_envelope_size_invalid")
    try:
        doc = json.loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise WitnessError("witness_envelope_invalid") from exc
    if (
        not isinstance(doc, dict)
        or set(doc) != {"key_id", "payload", "signature_ed25519"}
        or not isinstance(doc["payload"], dict)
        or not isinstance(doc["signature_ed25519"], str)
        or doc["key_id"] != hashlib.sha256(public_key_pem).hexdigest()[:16]
    ):
        raise WitnessError("witness_envelope_invalid")
    payload = doc["payload"]
    if (
        set(payload) != payload_keys
        or payload.get("type") != envelope_type
        or payload.get("repo") != WITNESS_REPO
    ):
        raise WitnessError("witness_binding_invalid")
    try:
        key = serialization.load_pem_public_key(public_key_pem)
    except (ValueError, TypeError) as exc:
        raise WitnessError("witness_public_key_invalid") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise WitnessError("witness_public_key_invalid")
    try:
        signature = base64.b64decode(doc["signature_ed25519"], validate=True)
        if len(signature) != 64:
            raise ValueError("signature length")
        key.verify(signature, witness_canonical(payload))
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise WitnessError("witness_signature_invalid") from exc
    checked, expiry = payload["checked_at"], payload["expires_at"]
    if (
        type(checked) not in (int, float) or type(expiry) not in (int, float)
        or not not_before <= checked <= now_epoch < expiry <= checked + WITNESS_MAX_TTL_S
    ):
        raise WitnessError("witness_expired_or_not_yet_valid")
    if payload.get("target_process_nonce") != target_nonce:
        raise WitnessError("witness_process_mismatch")
    return payload


def verify_witness_envelope(
    raw: bytes, *, public_key_pem: bytes, expected: Mapping[str, str],
    target_nonce: str, not_before: float, now_epoch: float,
) -> dict:
    """纯核验（不读盘、不采信任何自述）：信封格式/key_id/Ed25519/类型/仓库/
    ≤900 秒时效/目标进程 nonce/逐字段绑定。任一不符即 WitnessError。"""
    payload = _verify_witness_envelope_header(
        raw, public_key_pem=public_key_pem, payload_keys=_WITNESS_PAYLOAD_KEYS,
        envelope_type=WITNESS_ENVELOPE_TYPE, target_nonce=target_nonce,
        not_before=not_before, now_epoch=now_epoch,
    )
    for field, value in expected.items():
        if field not in payload or not hmac.compare_digest(
            str(payload[field]).encode("utf-8"), str(value).encode("utf-8"),
        ):
            raise WitnessError("witness_binding_mismatch")
    return dict(payload)


def verify_escalation_witness_envelope(
    raw: bytes, *, public_key_pem: bytes, expected: Mapping[str, Any],
    target_nonce: str, not_before: float, now_epoch: float,
) -> dict:
    """扩展见证（CLI 非见证类提权申请）信封纯核验：签名 / 类型 / 范围 / 逐字段绑定。"""
    payload = _verify_witness_envelope_header(
        raw, public_key_pem=public_key_pem, payload_keys=_ESCALATION_WITNESS_PAYLOAD_KEYS,
        envelope_type=ESCALATION_WITNESS_ENVELOPE_TYPE, target_nonce=target_nonce,
        not_before=not_before, now_epoch=now_epoch,
    )
    if (
        payload.get("scope") != ESCALATION_WITNESS_SCOPE
        or payload.get("request_kind") not in ESCALATION_WITNESS_KINDS
        or type(payload.get("command_len")) is not int or payload["command_len"] < 0
    ):
        raise WitnessError("witness_binding_invalid")
    for key in _ESCALATION_WITNESS_PAYLOAD_KEYS - {"command_len", "checked_at", "expires_at"}:
        if not isinstance(payload.get(key), str):
            raise WitnessError("witness_binding_invalid")
    if (
        not _SHA256_RE.fullmatch(payload["source_record_sha256"])
        or not _SHA256_RE.fullmatch(payload["command_sha256"])
        or (payload["host_request_sha256"] and not _SHA256_RE.fullmatch(payload["host_request_sha256"]))
        or not payload["source_request_id"] or not payload["session_id"]
    ):
        raise WitnessError("witness_binding_invalid")
    for field, value in expected.items():
        got = payload.get(field)
        if isinstance(value, int):
            if type(got) is not int or got != value:
                raise WitnessError("witness_binding_mismatch")
        elif not isinstance(got, str) or not hmac.compare_digest(
            got.encode("utf-8"), str(value).encode("utf-8"),
        ):
            raise WitnessError("witness_binding_mismatch")
    return dict(payload)


def _witness_trusted_dir(path: Path, owner: int) -> None:
    try:
        info = path.lstat()
    except OSError as exc:
        raise WitnessError("witness_store_unavailable") from exc
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
        raise WitnessError("witness_trust_root_untrusted")


def _witness_trusted_file(path: Path, owner: int) -> bytes:
    """只读既存普通文件：属主精确、非符号链接、硬链接数为 1、他人不可写、大小有界。"""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise WitnessError("witness_store_unavailable") from exc
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode) or info.st_uid != owner
            or info.st_mode & 0o022 or info.st_nlink != 1
            or not 0 < info.st_size <= WITNESS_MAX_BYTES
        ):
            raise WitnessError("witness_file_untrusted")
        raw = stream.read(WITNESS_MAX_BYTES + 1)
    if len(raw) != info.st_size:
        raise WitnessError("witness_file_changed")
    return raw


def load_witness_envelope(
    name: str, *, trust_root: str | Path | None = None,
    pattern: re.Pattern[str] = WITNESS_NAME_RE,
) -> tuple[bytes, bytes]:
    """从既有信任根读取 (公钥 PEM, 信封原始字节)；根与 trust/ 归 root、receipts/ 归见证用户。"""
    if not isinstance(name, str) or not pattern.fullmatch(name):
        raise WitnessError("witness_name_invalid")
    root = WITNESS_TRUST_ROOT if trust_root is None else Path(trust_root)
    trust, receipts = root / "trust", root / "receipts"
    _witness_trusted_dir(root, WITNESS_TRUST_UID)
    _witness_trusted_dir(trust, WITNESS_TRUST_UID)
    _witness_trusted_dir(receipts, WITNESS_RECEIPTS_UID)
    return (
        _witness_trusted_file(trust / "host-ed25519.pub.pem", WITNESS_TRUST_UID),
        _witness_trusted_file(receipts / name, WITNESS_RECEIPTS_UID),
    )


def _witness_git_text(worktree: str, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", worktree, "-c", "core.hooksPath=/dev/null", *args],
            env=_witness_git_env(), capture_output=True, timeout=15, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise WitnessError("lane_git_state_unavailable") from exc
    if done.returncode or len(done.stdout) > _WITNESS_DIFF_LIMIT:
        raise WitnessError("lane_git_state_unavailable")
    try:
        return done.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WitnessError("lane_diff_unavailable") from exc


def witness_candidate_facts(worktree: str, *, base: str, head: str, branch: str) -> str:
    """实时 git 事实复核（HEAD/分支引用/main/清洁/祖先关系），返回冻结 diff 的
    SHA256（口径同 HostVerifyAuthority._lane：去首尾空白后的 UTF-8 文本）。"""
    def text(*args: str) -> str:
        return _witness_git_text(worktree, *args).strip()

    if text("rev-parse", "--verify", "HEAD") != head:
        raise WitnessError("lane_head_drift")
    if text("rev-parse", "--verify", f"refs/heads/{branch}") != head:
        raise WitnessError("lane_branch_drift")
    if text("rev-parse", "--verify", "refs/heads/main") != base:
        raise WitnessError("lane_base_stale")
    if text("status", "--porcelain"):
        raise WitnessError("lane_worktree_dirty")
    if text("merge-base", base, head) != base:
        raise WitnessError("lane_base_not_ancestor")
    diff = text("diff", "--no-ext-diff", "--no-color", base, head)
    if not diff:
        raise WitnessError("lane_diff_empty")
    return hashlib.sha256(diff.encode("utf-8")).hexdigest()


# 可被同候选「指定审查 child 的严格更晚 PASS 行」结清的阻断态：均为非结论性义务
# （未完成 / 重启后未知 / 未取得终态），重开独立审查得到的新 PASS 按规则恢复。
# revise_or_fail 是真实负面结论，不在本集合——见证路径只有账本字节、无进程内终态
# 证明，不得凭账本 PASS 行自动覆盖负面结论（后续 PASS 不覆盖旧 BLOCK 义务）。
_WITNESS_PASS_SETTLEABLE_STATES = frozenset({
    "in_flight", "unknown_after_restart", "unavailable",
})


def _witness_obligation_key(row: dict) -> tuple[str, str, str]:
    return (str(row.get("lane_id") or ""), str(row.get("base") or ""),
            str(row.get("head") or ""))


def _witness_pass_settles(
    latest: dict[str, dict], pass_child_id: str, key: tuple[str, str, str],
) -> bool:
    """指定来源 child 的账本末行 PASS 是否（严格更晚地）结清同候选的旧非结论性阻断行。

    判据（任一不成立即 False/fail-closed）：
      · pass_child_id 的末行属于该精确候选且 state=pass，recorded_at 可解析；
      · 该候选不存在非 PASS 的其他状态行（任何负面结论绝不被覆盖）；
      · 每个非 PASS 行都是可结清的非结论性阻断态，recorded_at 可解析且严格早于 PASS。
    """
    pass_row = latest.get(pass_child_id)
    if not isinstance(pass_row, dict):
        return False
    if _witness_obligation_key(pass_row) != key or str(pass_row.get("state") or "") != "pass":
        return False
    pass_at = _parse_ts(str(pass_row.get("recorded_at") or ""))
    if pass_at is None:
        return False
    for row in latest.values():
        if _witness_obligation_key(row) != key:
            continue
        state = str(row.get("state") or "")
        if state == "pass":
            continue
        if state not in _WITNESS_PASS_SETTLEABLE_STATES:
            return False
        at = _parse_ts(str(row.get("recorded_at") or ""))
        if at is None or not (at < pass_at):
            return False
    return True


def blocking_review_obligations(
    audit_dir: str | Path, *, lane_id: str, base: str, head: str,
    pass_child_id: str = "",
) -> list[dict]:
    """R6 义务账本的拒绝方向投影：同一精确候选 (lane, base, head) 按 child 末行胜出
    后仍处于阻断态的行。账本不可读/损坏一律抛 WitnessError（无法证明无义务=有）。

    pass_child_id 非空时，仅当该来源 child 的末行 pass 严格更晚地结清同候选全部
    非结论性阻断行（见 _witness_pass_settles）才返回 []；缺时间戳/同秒并列/存在
    负面结论一律维持阻断（fail-closed）。缺省空串 = 不应用结清（最严格口径）。
    """
    path = Path(audit_dir) / "review_obligations.jsonl"
    if os.path.islink(path):
        raise WitnessError("obligation_ledger_untrusted")
    if not path.exists():
        return []
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise WitnessError("obligation_ledger_unavailable") from exc
    latest: dict[str, dict] = {}
    try:
        for line in raw.splitlines():
            if line.strip():
                row = json.loads(line)
                if isinstance(row, dict) and row.get("child_id"):
                    latest[str(row["child_id"])] = row
    except ValueError as exc:
        raise WitnessError("obligation_ledger_corrupt") from exc
    key = (lane_id, base, head)
    blocking = [
        row for row in latest.values()
        if _witness_obligation_key(row) == key
        and str(row.get("state") or "") in _WITNESS_BLOCKING_STATES
    ]
    if blocking and pass_child_id and _witness_pass_settles(latest, pass_child_id, key):
        return []
    return blocking


def _witness_facts(source: _ForeignRecord, *, source_rid: str, audit_dir: Path) -> dict:
    """来源卡 + Lane 账本 + 实时 git 事实 → 信封必须逐项相等的绑定（任一不符即拒绝）。"""
    from llm_loop.introspection.lane import LaneStore

    request = source.get("host_request")
    if not isinstance(request, dict) or request.get("host_scope") != WITNESS_SCOPE:
        raise WitnessError("source_scope_not_local_merge")
    base, head = str(request.get("host_base_sha") or ""), str(request.get("host_head_sha") or "")
    child = str(request.get("host_child_id") or "")
    review_sha = str(request.get("host_review_sha256") or "")
    model = str(request.get("host_reviewer_model") or "")
    if (
        not _SHA1_RE.fullmatch(base) or not _SHA1_RE.fullmatch(head)
        or not child.strip() or not _SHA256_RE.fullmatch(review_sha) or not model.strip()
    ):
        raise WitnessError("source_binding_incomplete")
    # 来源卡不可信（他进程签名、账本可被改写）：其展示文本必须与自带的摘要/长度自洽，
    # 否则新卡照抄的展示内容可能与真实绑定无关（展示-审批绑定从源头断裂）。
    command = str(source.get("command") or "")
    if (
        hashlib.sha256(command.encode("utf-8")).hexdigest() != str(source.get("command_sha256") or "")
        or source.get("command_len") != len(command)
    ):
        raise WitnessError("source_command_binding_invalid")
    session = str(source.get("session_id") or "")
    goal = str(source.get("origin_goal_id") or "")
    lane = LaneStore(audit_dir).get(str(request.get("host_lane_id") or ""))
    if (
        not isinstance(lane, dict) or lane.get("status") not in ("verifying", "merging")
        or not session or not goal or lane.get("owner_session_id") != session
        or lane.get("goal_id") != goal or lane.get("base_main_sha") != base
        or lane.get("head_sha") != head
    ):
        raise WitnessError("lane_owner_or_identity_mismatch")
    branch = str(lane.get("branch") or "")
    worktree = str(lane.get("worktree") or "")
    if (
        not branch or not os.path.isabs(worktree)
        or os.path.realpath(worktree) != worktree or not os.path.isdir(worktree)
    ):
        raise WitnessError("lane_identity_incomplete")
    return {
        "lane_id": str(lane["lane_id"]), "base_sha": base, "head_sha": head,
        "branch": branch, "worktree": worktree, "child_id": child,
        "review_sha256": review_sha, "reviewer_model": model, "owner_session_id": session,
        "goal_id": goal, "scope": WITNESS_SCOPE, "source_request_id": source_rid,
        "source_record_sha256": witness_record_digest(source._disk_rec),
        "frozen_diff_sha256": witness_candidate_facts(
            worktree, base=base, head=head, branch=branch,
        ),
    }


def _witness_source_managed_wait(source: Mapping[str, Any], facts: Mapping[str, str]) -> dict[str, str] | None:
    """来源卡的受管等待绑定 → 见证卡可继承的同一绑定；任何不一致即不继承（None）。

    受管等待只是 owner 会话给自己登记的唤醒提示（非授权、非凭证）。见证卡沿用
    同一绑定后，人工批准经既有 resume_enqueue_once 唤醒原 owner 会话。
    goal_id 必须等于信封绑定的 facts.goal_id，generation/workspace 必须与来源卡
    自身的 origin_* 快照逐项一致；否则拒绝继承（fail-closed，不退化为无绑定唤醒）。
    """
    wait = source.get("managed_wait")
    if not isinstance(wait, dict):
        return None
    goal_id = str(wait.get("goal_id") or "").strip()
    generation = str(wait.get("generation") or "").strip()
    workspace = str(wait.get("workspace") or "").strip()
    if not goal_id or not generation or not workspace or not os.path.isabs(workspace):
        return None
    if (
        goal_id != str(facts.get("goal_id") or "")
        or goal_id != str(source.get("origin_goal_id") or "")
        or generation != str(source.get("origin_goal_generation") or "")
        or workspace != str(source.get("origin_workspace") or "")
    ):
        return None
    inherited = {"goal_id": goal_id, "generation": generation, "workspace": workspace}
    at = str(wait.get("at") or "").strip()
    if at:
        inherited["at"] = at
    return inherited


def _escalation_host_request_facts(
    source: Mapping[str, Any], *, kind: str, session: str,
) -> str:
    """host_grant 的嵌套 host_request 逐项校验 + 规范摘要；command 不得携带。"""
    host = source.get("host_request")
    if kind != "host_grant":
        if host is not None:
            raise WitnessError("source_binding_incomplete")
        return ""
    if not isinstance(host, dict) or not host or not all(
        isinstance(k, str) and k.startswith("host_") for k in host
    ):
        raise WitnessError("source_host_request_invalid")
    ttl = host.get("host_ttl_s")
    raw_command = host.get("host_command_text")
    if (
        str(host.get("host_session_id") or "") != session
        or str(host.get("host_operation") or "") not in ("read", "write")
        or not os.path.isabs(str(host.get("host_canonical_path") or ""))
        or not os.path.isabs(str(host.get("host_cwd") or ""))
        or not _SHA256_RE.fullmatch(str(host.get("host_file_sha256") or ""))
        or not _SHA256_RE.fullmatch(str(host.get("host_command_sha256") or ""))
        or not isinstance(raw_command, str) or not raw_command
        or hashlib.sha256(raw_command.encode("utf-8")).hexdigest()
        != str(host.get("host_command_sha256") or "")
        or type(ttl) is not int or not 1 <= ttl <= 600
    ):
        raise WitnessError("source_host_request_invalid")
    try:
        return witness_value_digest(host)
    except (TypeError, ValueError) as exc:
        raise WitnessError("source_host_request_invalid") from exc


def _escalation_source_facts(source: _ForeignRecord, *, source_rid: str) -> dict[str, Any]:
    """来源卡不可信输入：逐项推导信封必须相等的绑定（命令哈希/长度自洽等）。"""
    kind = str(source.get("request_kind") or "")
    if kind not in ESCALATION_WITNESS_KINDS:
        raise WitnessError("source_request_kind_unsupported")
    command = source.get("command")
    if not isinstance(command, str) or not command:
        raise WitnessError("source_command_binding_invalid")
    sha = hashlib.sha256(command.encode("utf-8")).hexdigest()
    if (
        str(source.get("command_sha256") or "") != sha
        or source.get("command_len") != len(command)
    ):
        raise WitnessError("source_command_binding_invalid")
    tool_name = str(source.get("tool_name") or "").strip()
    session = str(source.get("session_id") or "").strip()
    if not tool_name or not session:
        raise WitnessError("source_binding_incomplete")
    goal = str(source.get("origin_goal_id") or "")
    generation = str(source.get("origin_goal_generation") or "")
    workspace = str(source.get("origin_workspace") or "")
    if workspace and not os.path.isabs(workspace):
        raise WitnessError("source_binding_incomplete")
    host_sha = _escalation_host_request_facts(source, kind=kind, session=session)
    return {
        "request_kind": kind, "tool_name": tool_name,
        "source_request_id": source_rid,
        "source_record_sha256": witness_record_digest(source._disk_rec),
        "command_sha256": sha, "command_len": len(command), "session_id": session,
        "origin_goal_id": goal, "origin_goal_generation": generation,
        "origin_workspace": workspace, "host_request_sha256": host_sha,
    }


def _is_escalation_witness_card(rec: Mapping[str, Any]) -> bool:
    """本进程发起的一张 command/host_grant 扩展见证卡（非 verify_receipt 见证）。"""
    return (
        rec.get("request_kind") in ESCALATION_WITNESS_KINDS
        and rec.get("requested_by") == ESCALATION_WITNESS_ORIGINATOR
        and isinstance(rec.get("host_witness"), dict)
    )


class _ForeignRecord(dict):
    """他进程签名记录的只读视图（R1 / M1.1 复审）.

    读路径以 `_sig_unverified=True` 内存标记呈现（create 幂等复用 / list
    投影 / decide / consume 各门控据此拒绝，P0-5 防线不回退）；持久层写回
    时按磁盘原样恢复——不代理签名、不混入任何派生字段，防止本进程写回
    改变原签名者的 MAC 覆盖载荷（旧版缺陷：标记混入载荷 → 原签名进程
    自己的记录也验签失败）。就地修改视图不落盘：本进程无权变更他进程
    记录状态。
    """

    __slots__ = ("_disk_rec",)

    def __init__(self, disk_rec: dict) -> None:
        super().__init__(disk_rec)
        super().__setitem__(_UNVERIFIED_FLAG, True)
        self._disk_rec = disk_rec


def _parse_ts(value: str) -> datetime | None:
    """ISO 时间解析；naive 时间按本地时区补齐（防 naive/aware 比较 TypeError）."""
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=system_local_now().tzinfo)
    return dt


def _effective_status(rec: dict) -> str:
    """统一状态投影（FR-09 / ESC-09）：approved 且令牌到期 → expired.

    list/get/wait_for_decision/consume 所有读取路径共用本函数，杜绝
    "面板 approved、AI 消费报过期"的边界翻转投影。与消费路径的
    fail-closed（FR-04）同语义：到期时间缺失/不可解析的 approved 记录
    一律投影为 expired——合法 decide() 必写 token_expires_at，缺失只可能
    来自损坏/手工改写，投影与 consume 三层一致拒绝，不再各自表述。
    """
    if rec.get("status") != "approved":
        return str(rec.get("status") or "")
    if rec.get("request_kind") in ("host_grant", "verify_receipt", "obligation_settle", WITNESS_KIND):
        # DESIGN-20261114（Deepin P0）: host-grant 类不铸一次性令牌，生命周期由
        # 持久 grant/义务账本（obligation_settle 结清行）承担，不依赖一次性令牌；
        # 持久 grant 文件的 expires_at 承担（执行消费侧全维度校验）；
        # approved+无 host_grant_id 的签发中断态由 escalation_wait 显式提示重新申请。
        return "approved"
    exp = str(rec.get("token_expires_at") or "")
    if not exp:
        return "expired"
    exp_dt = _parse_ts(exp)
    if exp_dt is None or exp_dt < system_local_now():
        return "expired"
    return "approved"


def _public(rec: dict) -> dict:
    """对外视图（剥除令牌——令牌只回给请求方 wait 结果，永不经 web 面板）."""
    out = dict(rec)
    out.pop("token", None)
    # FR-09: 所有对外投影走统一状态计算（approved+到期 → expired）。
    out["status"] = _effective_status(rec)
    # P0-5 展示-审批绑定字段兜底：旧记录缺 command_sha256/command_len 时按
    # command 原文派生（sha256 确定性，读时派生与写时一致），web 端无需特判。
    command = out.get("command")
    if isinstance(command, str):
        if not out.get("command_sha256"):
            out["command_sha256"] = hashlib.sha256(command.encode("utf-8")).hexdigest()
        if not isinstance(out.get("command_len"), int):
            out["command_len"] = len(command)
    return out


class EscalationStore:
    """提权请求/决定/令牌的持久存储（data/audit/escalation_requests.json）."""

    def __init__(
        self, path: str | Path,
        goal_identity_getter: Callable[[str], tuple[str, str] | None] | None = None,
    ) -> None:
        self._path = Path(path)
        self._lock_path = self._path.with_suffix(".lock")
        self._log_path = self._path.parent / "escalation_log.jsonl"
        self._goal_identity_getter = goal_identity_getter

    def _origin_fields(self, session_id: str) -> dict[str, str]:
        """Snapshot origin metadata; never use it as execution authority."""
        if not session_id or current_session_id.get() != session_id:
            return {}
        fields = {"origin_run_generation": current_run_generation.get() or ""}
        if self._goal_identity_getter is not None:
            try:
                identity = self._goal_identity_getter(session_id)
                if identity:
                    fields["origin_goal_id"] = identity[0]
                    fields["origin_goal_generation"] = identity[1]
                    if current_workspace_root.get():
                        fields["origin_workspace"] = str(Path(current_workspace_root.get()).resolve())
            except (OSError, ValueError, RuntimeError):
                logger.warning("escalation origin Goal unavailable", exc_info=True)
        return fields

    # ── 基础 IO ──
    @staticmethod
    def _private_fd(path: Path, flags: int) -> int:
        """Open only an owner-controlled, non-symlink file, mode 0600.

        Pre-existing 0644 records are repaired on the opened inode before
        reading their potentially live approval token.
        """
        fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
            ):
                raise PermissionError("escalation file ownership/type invalid")
            if stat.S_IMODE(info.st_mode) & 0o077:
                os.fchmod(fd, 0o600)
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _private_parent(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        info = self._path.parent.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
        ):
            raise PermissionError("escalation audit directory not owner-controlled")

    def _load(self) -> list[dict]:
        try:
            fd = self._private_fd(self._path, os.O_RDONLY)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            raw = f.read()
        try:
            data = json.loads(raw or "[]")
        except json.JSONDecodeError as exc:
            raise ValueError("escalation state corrupt; refusing overwrite") from exc
        if not isinstance(data, list):
            raise ValueError("escalation state not a list; refusing overwrite")
        valid: list[dict] = []
        dropped = 0
        cross_process = 0
        for rec in data:
            if not isinstance(rec, dict):
                dropped += 1
                continue
            # R1（M1.1 复审）: 磁盘载荷里的 _sig_unverified 是旧版写回污染的
            # 派生标记——旧版 _save 从不重签标记记录，故盘上任何有效 sig 均
            # 覆盖「无标记载荷」。剥离标记后按 MAC 受控验证：
            #   匹配   → 本进程签名记录曾被污染，恢复为可验证记录（受控迁移）；
            #   不匹配 → 真他进程/伪造记录 → 只读视图（审批/消费拒绝不回退）。
            # 准入审核P1-1(2026-10-25): 跨进程记录原样保留展示，不再静默丢弃；
            # 重启后本进程旧记录同样按不可验证处理（fail-closed：未决需重新发起）。
            probe = {k: v for k, v in rec.items() if k != _UNVERIFIED_FLAG}
            if hmac.compare_digest(str(probe.get("sig") or ""), _record_mac(probe)):
                valid.append(probe)
                continue
            valid.append(_ForeignRecord(probe))
            cross_process += 1
        if dropped:
            logger.warning(
                "escalation 状态含 %d 条结构损坏记录（非 dict），已忽略", dropped
            )
        if cross_process:
            logger.info(
                "escalation 状态含 %d 条他进程签名记录（保留展示；审批/消费拒绝）",
                cross_process,
            )
        return valid

    def _save(self, records: list[dict]) -> None:
        self._private_parent()
        # R1（M1.1 复审）: 持久层零派生字段——他进程签名记录按磁盘原样写回
        # （不重签、不丢弃、不混入 _sig_unverified），本进程写回不得改变原
        # 签名者的 MAC 覆盖载荷；本进程记录剥离标记后重签。视图层就地修改
        # 他进程记录一律不落盘。
        out_records: list[dict] = []
        for rec in records:
            if isinstance(rec, _ForeignRecord):
                out_records.append(dict(rec._disk_rec))
                continue
            if isinstance(rec, dict):
                rec.pop(_UNVERIFIED_FLAG, None)
                rec["sig"] = _record_mac(rec)
                out_records.append(rec)
        # Explicit O_EXCL | O_NOFOLLOW durable-create primitive is both
        # race-safe and visible to the repository durability-write scanner.
        tmp = self._path.with_name(
            f".{self._path.name}.{secrets.token_hex(16)}.tmp"
        )
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(out_records, ensure_ascii=False, indent=1))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._path)
        finally:
            tmp.unlink(missing_ok=True)

    def _log(self, event: str, rec: dict, extra: dict | None = None) -> None:
        try:
            self._private_parent()
            line = {
                "ts": _now(),
                "event": event,
                "id": rec.get("id", ""),
                "tool_name": rec.get("tool_name", ""),
                "command_sha256": rec.get("command_sha256", ""),
                "status": rec.get("status", ""),
            }
            if extra:
                line.update(extra)
            with os.fdopen(
                self._private_fd(self._log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT),
                "a", encoding="utf-8",
            ) as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            logger.warning("提权审计写失败（不影响主流程）", exc_info=True)

    def _mutate(self, fn) -> list[dict]:
        """锁内 读-改-写（flock 跨进程 + 进程锁跨线程）。"""
        self._private_parent()
        with _PROC_LOCK, os.fdopen(
            self._private_fd(self._lock_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT),
            "a", encoding="utf-8",
        ) as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                records = self._load()
                records = fn(records) or records
                self._save(records)
                return records
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    # ── 对外 API ──
    def create(
        self,
        *,
        tool_name: str,
        command: str,
        justification: str,
        session_id: str = "",
        requested_by: str = "ai",
        kind: str = "command",
        extra: Mapping[str, Any] | None = None,
        origin_goal_id: str = "",
    ) -> dict:
        """创建提权申请（同会话同命令的 pending 请求幂等复用）.

        哈希基准契约：``command`` 即令牌绑定的**精确命令文本**（SHA256，改一字符即废）。
        argv 结构化执行类申请**必须提交 ``shlex.join(argv)`` 规范化文本**——上游
        ``execute_command.py`` 以 ``shlex.join(argv)`` 为守卫与令牌校验的统一哈希
        基准；此处若提交其他拼法（如手工空格拼接、repr、json），审批落库的哈希
        与执行侧实际基准不一致，令牌在 consume/consume_for_execution 时必然校验
        失败（fail-closed，放行永远不会发生，只是浪费一轮人工审批）。
        """
        if kind not in ("command", "host_grant", "verify_receipt", "obligation_settle"):
            raise ValueError(f"unknown escalation kind: {kind}")
        sha = hashlib.sha256(command.encode("utf-8")).hexdigest()
        origin_fields = self._origin_fields(session_id)
        if origin_goal_id:
            origin_fields["origin_goal_id"] = origin_goal_id  # 受管等待登记（签名覆盖）
        created: dict | None = None

        def _fn(records: list[dict]) -> list[dict]:
            nonlocal created
            for r in records:
                if (
                    r.get("status") == "pending"
                    # ESC-03（FR-03）: 跨进程签名失效的 pending 不得幂等复用——
                    # 复用旧 ID 会让 AI 永远等一个面板无法审批的记录。
                    and not r.get("_sig_unverified")
                    and r.get("command_sha256") == sha
                    and r.get("session_id") == session_id
                    and r.get("request_kind", "command") == kind
                    and r.get("tool_name") == tool_name
                    and all(r.get(k) == origin_fields.get(k) for k in
                            ("origin_goal_id", "origin_goal_generation", "origin_workspace"))
                ):
                    created = r
                    return records  # 幂等复用已有 pending
            rid = "ESC-" + system_local_now().strftime("%Y%m%d") + "-" + secrets.token_hex(4)
            rec = {
                "id": rid,
                "tool_name": tool_name,
                "command": command,
                "command_sha256": sha,
                "command_len": len(command),  # P0-5 展示-审批绑定（截断展示时 UI 可对齐真实长度）
                "justification": justification[:2000],
                "session_id": session_id,
                **origin_fields,
                "requested_by": requested_by,
                "status": "pending",
                "created_at": _now(),
                "decided_at": "",
                "consumed_at": "",
                "decided_by": "",
                "decision_note": "",
                "token": "",
                "token_expires_at": "",
                "request_kind": kind,
            }
            if extra:
                # host-grant 类申请的冻结字段（嵌套 host_request dict；键须 host_ 前缀）
                for k in extra:
                    if not str(k).startswith("host_"):
                        raise ValueError(f"bad extra key: {k}")
                rec["host_request"] = dict(extra)
            records.append(rec)
            created = rec
            self._log("request_created", rec)
            return records

        self._mutate(_fn)
        if created is not None:
            return _public(created)
        return {"status": "pending", "command_sha256": sha, "session_id": session_id}

    def register_managed_wait(self, rid: str) -> bool:
        """Bind a deferred approval to its real owner and original Goal.

        No model-supplied scope or authority. Pending/approved covers the race
        where the human decides just after the wait timed out. Legacy unbound
        requests and foreign signatures remain manual; this is only a wake hint.
        """
        sid, workspace = current_session_id.get(), current_workspace_root.get()
        if not sid or not workspace or self._goal_identity_getter is None:
            return False
        identity = self._goal_identity_getter(sid)
        if not identity or not all(identity):
            return False
        goal_id, generation = identity
        workspace = str(Path(workspace).resolve())
        binding = {"goal_id": goal_id, "generation": generation, "workspace": workspace}
        bound = False

        def _fn(records: list[dict]) -> list[dict]:
            nonlocal bound
            for r in records:
                if (r.get("id") != rid or r.get("_sig_unverified")
                        or r.get("session_id") != sid
                        or r.get("request_kind", "command") not in ("command", "host_grant", "verify_receipt")
                        or r.get("status") not in ("pending", "approved")
                        or r.get("origin_goal_id") != goal_id
                        or r.get("origin_goal_generation") != generation
                        or r.get("origin_workspace") != workspace):
                    continue
                existing = r.get("managed_wait")
                if existing:
                    bound = all(existing.get(k) == v for k, v in binding.items())
                else:
                    r["managed_wait"] = {**binding, "at": _now()}
                    bound = True
                break
            return records

        self._mutate(_fn)
        return bound

    def pending_resumes(self, *, now_epoch: float | None = None) -> list[dict]:
        """Signed, live approval candidates; no grant or token consumption.

        开头执行两轮有界见证补扫（Web 宿主既有恢复 tick 是唯一生产调用方）：
        verify_receipt 来源卡与 command/host_grant 来源卡分别发布待见证请求、或依据
        有效见证信封发起一张**待审**新卡；绝不签发凭证（签发只经 HostVerifyAuthority）。
        补扫的任何异常都不得让审批接续补扫本身失效。
        """
        now = time.time() if now_epoch is None else now_epoch
        for scan in (self.scan_witness_requests, self.scan_escalation_witness_requests):
            try:
                scan()
            except Exception:  # noqa: BLE001 — 旁路补扫永不打断审批接续
                logger.warning("见证补扫异常（已忽略，不影响审批接续补扫）", exc_info=True)
        return [r for r in self._load() if r.get("session_id") and approval_resume_active(r, now_epoch=now, audit_dir=self._path.parent)]

    def get(self, rid: str) -> dict | None:
        for r in self._load():
            if r.get("id") == rid:
                # FR-09: get 同样走统一状态投影（面板/详情读到 approved+到期
                # 记录时呈 expired，与 list/wait/consume 一致）。
                out = dict(r)
                out["status"] = _effective_status(r)
                return out
        return None

    def list(self, status: str = "", limit: int = 50, before_id: str = "") -> list[dict]:
        # R4（M1.1 复审）: before_id 稳定游标——返回比该记录更旧的记录，待审
        # 队列可单调读完且新记录到达不使页偏移。游标记录已不在列表（被消费/
        # 挤出保留窗口）时降级从头读取，由调用方按 id 去重合并，不静默吞页。
        records = self._load()
        if before_id:
            for i, rec in enumerate(records):
                if rec.get("id") == before_id:
                    records = records[:i]
                    break
        out = []
        for r in reversed(records):  # 新→旧
            eff = _effective_status(r)
            # FR-03/FR-07: 待审专用查询排除跨进程失效记录——面板永远无法
            # 审批它们（decide 会拒绝签名失效），出现在待审队列只会误导。
            if status == "pending" and r.get("_sig_unverified"):
                continue
            if status and eff != status:
                continue  # FR-09: 过滤按统一投影状态，过期记录不再匹配 approved
            out.append(_public(r))
            if len(out) >= limit:
                break
        return out

    def pending_count(self) -> int:
        # 未验证记录不可审批，不计入可操作 pending（防伪造刷量）。
        return sum(
            1
            for r in self._load()
            if r.get("status") == "pending" and not r.get("_sig_unverified")
        )

    def _settle_rejected_issue(
        self, rec: dict, exc: IssueVerifyError, *,
        decision: str, decided_by: str, channel: str, note: str,
    ) -> str:
        """Host 拒绝签发 → 把申请落为终态 failed，返回给审批路由的原因串.

        只能由 decide() 在 _mutate 的同一把锁内调用：与决定同锁落库，不留「签发
        已失败但记录仍 pending」的窗口。token 恒空、状态不是 approved——没有授予
        任何东西。审计两处落笔、各记一事：这里的 issue_failed（escalation_log.jsonl）
        是申请状态迁移记录；审批路由另写 host_verify_issue_failed
        （escalation_review_log.jsonl）记这次人工批准的尝试结果，统计时勿相加。
        """
        detail = str(exc).strip()[:200] or type(exc).__name__
        now = _now()
        rec["status"] = "failed"
        rec["decided_at"] = now
        rec["decided_by"] = decided_by
        rec["decision_channel"] = channel
        rec["decision_note"] = note[:1000]
        rec["last_issue_error"] = detail
        rec["issue_failed_at"] = now
        self._log(
            "issue_failed", rec,
            {"decision": decision, "detail": detail, "decided_by": decided_by, "channel": channel},
        )
        return f"{ISSUE_FAILED_REASON_PREFIX}: {detail}"

    def decide(
        self,
        rid: str,
        decision: str,
        *,
        decided_by: str = "",
        note: str = "",
        ttl_minutes: int = 10,
        expected_sha256: str = "",
        channel: str = "",
        host_grant_id: str = "",
        issue_verify: Callable[[dict], str] | None = None,
    ) -> tuple[dict | None, str]:
        """人工决定（仅 pending 可决；approved 铸造一次性令牌 + TTL）.

        P0-5（安全审查建议书 2026-10-25 S0-2）:
        - decided_by / channel 由调用方**服务端派生**后传入（web 端点按
          浏览器会话/回环派生；本层不猜来源，缺省空串如实留空，不再伪造
          "web_panel" 假身份）。
        - expected_sha256: 展示-审批绑定（防 TOCTOU）。非空时必须等于记录的
          command_sha256，否则拒绝（stale_review）。为空 = 旧调用方兼容：
          内部用记录自身 sha 填充（等价于对当前记录自证；不放宽 web 端点
          "必填且一致"的校验）。
        verify_receipt 签发（EVO-20261127-dd37be50）: Host 回调抛 IssueVerifyError
        = 该申请的签发材料不可成立 → 同锁内转终态 failed 并留下可见原因
        （last_issue_error / issue_failed_at），返回 (None, "host_verify_issue_failed: …")；
        未签发任何凭证。其它异常照旧上抛，申请保持 pending。
        """
        if decision not in ("approved", "denied"):
            return None, f"非法决定值: {decision}"
        if host_grant_id and decision != "approved":
            return None, "host_grant_id 仅在 approved 决定时可携带"

        result: dict | None = None
        reason = ""

        def _fn(records: list[dict]) -> list[dict]:
            nonlocal result, reason
            for r in records:
                if r.get("id") != rid:
                    continue
                if r.get("_sig_unverified"):
                    # 准入审核P1-1: 他进程/跨重启签名记录，无法验证来源，
                    # 拒绝审批（防伪造；P0-5 防线不回退）。
                    reason = "该请求由其他进程签名发起，本面板无法验证来源，拒绝审批"
                    return records
                if r.get("status") != "pending":
                    reason = f"请求当前状态为 {r.get('status')}，仅 pending 可审批"
                    return records
                rec_sha = str(r.get("command_sha256") or "")
                expected = (expected_sha256 or "").strip().lower()
                if not expected:
                    expected = rec_sha.lower()  # 旧调用方兼容：以记录自身 sha 填充
                if expected != rec_sha.lower():
                    reason = (
                        "stale_review: expected_sha256 与待审记录的 command_sha256 不一致"
                        "（展示-审批绑定失败，请重新打开详情后再审批）"
                    )
                    return records
                if decision == "approved" and _is_escalation_witness_card(r):
                    # 扩展见证卡：批准前在锁内复核信封时效/来源卡/Git 无关绑定仍成立；
                    # 失效即拒绝（不改状态、零副作用），由人工拒绝后重新见证。
                    try:
                        self.revalidate_escalation_witness(r)
                    except WitnessError as exc:
                        reason = f"witness_revalidation_failed: {exc.reason_code}"
                        return records
                # verify_receipt is a Host-owned effect, never an escalation
                # token. Issue under the same pending/CAS lock. A Host rejection
                # (IssueVerifyError) moves the request to terminal failed with
                # a visible reason; any other exception leaves it pending. Neither
                # path grants generic audit writes.
                verify_receipt_id = ""
                if decision == "approved" and r.get("request_kind") == WITNESS_KIND:
                    reason = self._decide_witnessed(r, decided_by, channel, note, issue_verify) or ""
                    result = None if reason else r
                    return records
                if decision == "approved" and r.get("request_kind") in (
                    "verify_receipt", "obligation_settle",
                ):
                    if channel == "web_session" and decided_by.startswith("web:session:"):
                        pass
                    elif channel == "delivery_authorization" and decided_by.startswith(
                        "delivery_authorization:"
                    ):
                        if str(r.get("request_kind") or "") != "verify_receipt":
                            reason = "human_auth_required"
                            return records
                        env = None
                        try:
                            from llm_loop.core.delivery_authorization import (
                                resolve_session_envelope,
                            )

                            env = resolve_session_envelope(
                                str(self._path.parent),
                                str(r.get("session_id") or ""),
                                capability="local_integration",
                            )
                        except Exception:  # noqa: BLE001 - 不可读即拒绝
                            env = None
                        li = (env.get("capabilities") or {}).get("local_integration") if env else None
                        env_id = decided_by.split(":", 1)[1]
                        if (
                            not env
                            or str(env.get("envelope_id") or "") != env_id
                            or not isinstance(li, dict)
                            or not li.get("merge_to_main")
                        ):
                            reason = "delivery_authorization_required"
                            return records
                    else:
                        reason = "human_auth_required"
                        return records
                    if issue_verify is None:
                        reason = "verify_receipt_requires_host_issuer"
                        return records
                    try:
                        verify_receipt_id = issue_verify(dict(r))
                    except IssueVerifyError as exc:
                        reason = self._settle_rejected_issue(
                            r, exc, decision=decision, decided_by=decided_by,
                            channel=channel, note=note,
                        )
                        return records
                    if not verify_receipt_id:
                        raise ValueError("host verify issuer returned empty receipt_id")
                r["status"] = decision
                r["decided_at"] = _now()
                r["decided_by"] = decided_by
                r["decision_channel"] = channel
                r["decision_note"] = note[:1000]
                if decision == "approved":
                    if verify_receipt_id:
                        r["token"] = ""
                        r["token_expires_at"] = ""
                        if r.get("request_kind") == "obligation_settle":
                            r["obligation_settle_id"] = verify_receipt_id
                        else:
                            r["verify_receipt_id"] = verify_receipt_id
                    elif host_grant_id:
                        # host_grant 类：批准即由调用方关联持久 HostCapabilityGrant，
                        # 本记录不铸一次性灾难令牌（token 恒空）。
                        r["token"] = ""
                        r["token_expires_at"] = ""
                        r["host_grant_id"] = host_grant_id
                    else:
                        r["token"] = secrets.token_urlsafe(24)
                        r["token_expires_at"] = (
                            system_local_now() + timedelta(minutes=max(1, int(ttl_minutes)))
                        ).isoformat()
                result = r
                self._log(
                    "decided",
                    r,
                    {"decision": decision, "note": note[:300], "decided_by": decided_by, "channel": channel},
                )
                return records
            reason = f"请求不存在: {rid}"
            return records

        self._mutate(_fn)
        return (_public(result) if result is not None else None), reason

    def wait_for_decision(self, rid: str, timeout_s: float, poll_s: float = 2.0) -> dict | None:
        """轮询等待决定（AI 侧闭环接收——批准/拒绝/超时返回当前态）。

        本进程已用 Host 扩展见证把该外进程来源卡接入为同命令/同会话的见证卡时，
        改等该见证卡（owner 会话仍用原 request_id 即可读到本进程批准后的结果）；
        CLI 等其它进程没有本进程见证卡，行为不变（_sig_unverified 仍立即失败）。
        """
        alias = self._witnessed_escalation_alias(rid)
        wait_id = str(alias.get("id") or "") if alias is not None else rid
        deadline = time.monotonic() + max(0.0, timeout_s)
        interval = max(0.5, min(poll_s, 2.0))
        while True:
            rec = self.get(wait_id)
            # ESC-03（FR-03）: 签名失效记录立即返回（调用方快速失败提示重新
            # 申请），不再静默等满超时让 AI 困在永不可审批的记录上。
            if rec is None or rec.get("_sig_unverified"):
                return rec
            if rec.get("status") != "pending":
                return rec
            if time.monotonic() >= deadline:
                return rec
            time.sleep(interval)

    def consume(self, token: str, tool_name: str, command: str) -> tuple[dict | None, str]:
        """消耗一次性令牌（成功 = 本次灾难层放行；失败给出精确原因）.

        ``command`` 口径与 create() 契约一致：argv 类申请传 ``shlex.join(argv)``。
        """
        sha = hashlib.sha256(command.encode("utf-8")).hexdigest()

        result: dict | None = None
        reason = ""

        def _fn(records: list[dict]) -> list[dict]:
            nonlocal result, reason
            hit = next((r for r in records if r.get("token") and r.get("token") == token), None)
            if hit is None:
                reason = "令牌不存在（或从未批准）"
                return records
            if hit.get("_sig_unverified"):
                # 准入审核P1-1: 他进程签名记录，本进程无法验证，拒绝消费（防伪造）。
                reason = "令牌记录由其他进程签名，本进程无法验证，拒绝消费"
                return records
            if hit.get("status") == "consumed":
                reason = f"令牌已使用过（单次有效，请求 {hit.get('id')}）"
                return records
            if hit.get("status") != "approved":
                reason = f"请求状态为 {hit.get('status')}，非 approved"
                return records
            exp = str(hit.get("token_expires_at") or "")
            exp_dt = _parse_ts(exp) if exp else None
            if exp_dt is None:
                # ESC-04（FR-04）: 到期时间缺失/格式非法一律 fail-closed——
                # 拒绝消费并作废令牌（置 expired+清 token），杜绝
                # "无到期时间 = 永久有效"。下方工具名/命令哈希强绑定不再兜底放行。
                hit["status"] = "expired"
                hit["token"] = ""
                self._log("token_invalid_expiry", hit)
                reason = "令牌到期时间缺失或不可解析（fail-closed，令牌已作废）"
                return records
            if exp_dt < system_local_now():
                hit["status"] = "expired"
                self._log("token_expired", hit)
                reason = f"令牌已过期（{exp}）"
                return records
            if hit.get("tool_name") != tool_name:
                reason = f"令牌绑定的工具是 {hit.get('tool_name')}，不是 {tool_name}"
                return records
            if hit.get("command_sha256") != sha:
                reason = "命令与审批时不一致（令牌绑定批准时的精确命令文本，不可移植）"
                return records
            hit["status"] = "consumed"
            hit["consumed_at"] = _now()
            self._log("token_consumed", hit, {"tool_name_at_use": tool_name})
            result = hit
            return records

        self._mutate(_fn)
        return (_public(result) if result is not None else None), reason

    # ── P2-3（安全建议书 2026-10-25）: 执行侧三重绑定消费 ──

    def consume_for_execution(
        self, escalation_id: str, token: str, command_sha256: str
    ) -> tuple[dict | None, str]:
        """按 (提权请求 id, 令牌, 命令哈希) 三重绑定校验并一次性消费令牌.

        与既有 consume() 的差异（既有方法语义不变，registry 层继续使用）:
        - 显式绑定 escalation_id：拿 A 记录的令牌无法冒充 B 记录（consume 只按
          令牌反查，本方法要求 id 与令牌同源同记录）；
        - 直接以调用方算好的 command_sha256 对账——argv 结构化执行模式下哈希
          基准为 shlex.join(argv) 的字符串（与 create() 时登记的文本对齐）。

        校验链: 请求存在 → 令牌与记录匹配（constant-time）→ 未使用 →
        决定为 approved → 未过期 → 命令哈希一致。任一失败：记录不变、阻断
        保持，返回**可对外**的精确原因（不含令牌本体）。成功：记录置
        consumed（单次有效）并追加 token_consumed 审计（via 字段区分通道）。
        """
        escalation_id = str(escalation_id or "").strip()
        token = str(token or "")
        want_sha = str(command_sha256 or "").strip().lower()
        if not escalation_id or not token or not want_sha:
            return None, "提权参数不完整（escalation_id / token / command_sha256 均不可为空）"

        result: dict | None = None
        reason = ""

        def _fn(records: list[dict]) -> list[dict]:
            nonlocal result, reason
            hit = next((r for r in records if r.get("id") == escalation_id), None)
            if hit is None:
                reason = f"提权请求不存在: {escalation_id}"
                return records
            if hit.get("_sig_unverified"):
                # 准入审核P1-1: 他进程签名记录，本进程无法验证，拒绝消费（防伪造）。
                reason = "提权记录由其他进程签名，本进程无法验证，拒绝消费"
                return records
            stored_token = str(hit.get("token") or "")
            if not stored_token or not secrets.compare_digest(stored_token, token):
                reason = "令牌与提权请求不匹配（不泄露令牌本体）"
                return records
            if hit.get("status") == "consumed":
                reason = "令牌已使用过（单次有效）"
                return records
            if hit.get("status") != "approved":
                reason = f"请求决定状态为 {hit.get('status')}，非 approved"
                return records
            exp = str(hit.get("token_expires_at") or "")
            exp_dt = _parse_ts(exp) if exp else None
            if exp_dt is None:
                # ESC-04（FR-04）: 与 consume() 同语义——到期时间缺失/不可解析
                # 一律 fail-closed 作废令牌，不再跳过过期判定。
                hit["status"] = "expired"
                hit["token"] = ""
                self._log("token_invalid_expiry", hit)
                reason = "令牌到期时间缺失或不可解析（fail-closed，令牌已作废）"
                return records
            if exp_dt < system_local_now():
                hit["status"] = "expired"
                self._log("token_expired", hit)
                reason = f"令牌已过期（{exp}）"
                return records
            if str(hit.get("command_sha256") or "").lower() != want_sha:
                reason = "命令与审批时不一致（令牌绑定批准时的精确命令文本，不可移植）"
                return records
            hit["status"] = "consumed"
            hit["consumed_at"] = _now()
            self._log("token_consumed", hit, {"via": "consume_for_execution"})
            result = hit
            return records

        self._mutate(_fn)
        return (_public(result) if result is not None else None), reason

    # ── 跨进程 verify-receipt 审批：Web 可信发起新卡（见证桥）──────────────────
    def _witness_source(self, source_rid: str) -> _ForeignRecord:
        """来源卡必须是**他进程签名**的 pending verify_receipt 申请（否则走既有流程）。"""
        source = next(
            (r for r in self._load() if isinstance(r, dict) and r.get("id") == source_rid), None,
        )
        if source is None:
            raise WitnessError("source_request_not_found")
        if not isinstance(source, _ForeignRecord):
            raise WitnessError("source_not_foreign_signed")
        if source.get("status") != "pending" or source.get("request_kind") != "verify_receipt":
            raise WitnessError("source_request_not_pending_verify_receipt")
        return source

    @staticmethod
    def _witness_unblocked(facts: dict, audit_dir: Path) -> None:
        """R6：同一精确候选存在未结清的阻断性审查义务即拒绝。

        唯一放行：来源卡绑定的审查 child 本身在账本末行已结算为 pass，且其
        recorded_at 严格晚于同候选全部非结论性阻断行（in_flight /
        unknown_after_restart / unavailable），PASS 之后没有更晚的非 PASS 行——
        进程重启后重开的独立审查得到的新 PASS 由此结清旧尝试。REVISE 等负面
        结论不在此列（后续 PASS 不覆盖旧义务）；时间戳缺失或同秒并列一律按
        仍阻断处理（fail-closed）。
        """
        if blocking_review_obligations(
            audit_dir, lane_id=facts["lane_id"], base=facts["base_sha"], head=facts["head_sha"],
            pass_child_id=str(facts.get("child_id") or ""),
        ):
            raise WitnessError("independent_review_obligation_unsettled")

    def _witness_request(self, source_rid: str) -> tuple[dict, dict]:
        """(绑定事实, 未签名请求)。来源卡/Lane 账本/git 事实任一不成立即 WitnessError。"""
        facts = _witness_facts(
            self._witness_source(source_rid), source_rid=source_rid, audit_dir=self._path.parent,
        )
        return facts, {
            "type": WITNESS_ENVELOPE_TYPE, "repo": WITNESS_REPO, **facts,
            "target_process_nonce": _WITNESS_PROCESS_NONCE,
            "envelope_name": witness_envelope_name(
                facts["source_record_sha256"], _WITNESS_PROCESS_NONCE,
            ),
            "note": "未签名请求：不含任何授权。须由运营者经既有独立 Host 见证签发端核对后签发。",
        }

    def witness_resume_request(self, source_rid: str) -> dict:
        """只读：为一张外进程 pending verify_receipt 卡导出「待见证」请求（未签名、非授权）。

        供运营者在既有独立 Host 见证签发端对照签发；含本审批进程 nonce——信封只对
        当前审批进程有效。来源卡/Lane 账本/git 事实任一不成立即 WitnessError。
        """
        return self._witness_request(source_rid)[1]

    def _witness_request_path(self, envelope_name: str) -> Path:
        return (self._path.parent / WITNESS_REQUEST_DIRNAME
                / (envelope_name[: -len(".json")] + ".request.json"))

    def publish_witness_resume_request(self, source_rid: str) -> dict:
        """把「待见证请求」原子写入审计目录（未签名、非授权、不参与任何判定）。

        仅供运营者对照签发，内容即 witness_resume_request()。同一精确候选存在阻断性
        审查义务（R6）时不发布：见证路径对该候选同样拒绝，不该请运营者白签一次。
        目录/文件须为本进程用户私有（他人可读写或符号链接一律 WitnessError）。
        """
        facts, request = self._witness_request(source_rid)
        self._witness_unblocked(facts, self._path.parent)
        raw = json.dumps(request, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
        if not self._write_witness_request(
            WITNESS_REQUEST_DIRNAME, str(request["envelope_name"]), raw,
        ):
            return request  # 内容未变：不重写、不重复记审计
        self._log("witness_request_published", {
            "id": source_rid, "tool_name": "verify_receipt_issue",
            "command_sha256": facts["source_record_sha256"], "status": "witness_request",
        }, {"envelope_name": request["envelope_name"], "frozen_diff_sha256": facts["frozen_diff_sha256"]})
        return request

    def _publish_witness_request(
        self, source_rid: str, envelope_name: str, clock: float, refresh_s: float,
    ) -> list[str]:
        """节流发布：refresh_s 窗口内不重复评估（不跑 git）；失败同样计入窗口。

        唯一例外：上次已发布而请求文件已被删除 → 窗口内也立即重发。
        """
        path = self._witness_request_path(envelope_name)
        last = _WITNESS_SCAN_ATTEMPTS.get(source_rid)
        if (last is not None and clock - last[0] < max(0.0, float(refresh_s))
                and (not last[1] or (path.is_file() and not path.is_symlink()))):
            return []
        if len(_WITNESS_SCAN_ATTEMPTS) >= 256:
            _WITNESS_SCAN_ATTEMPTS.clear()
        _WITNESS_SCAN_ATTEMPTS[source_rid] = (clock, False)
        self.publish_witness_resume_request(source_rid)
        _WITNESS_SCAN_ATTEMPTS[source_rid] = (clock, True)
        return [source_rid]

    @staticmethod
    def _log_witness_held(source_rid: str, reason: str) -> None:
        if _WITNESS_SCAN_LOGGED.get(source_rid) == reason:
            return  # 同一原因不随 tick 重复刷日志
        if len(_WITNESS_SCAN_LOGGED) >= 256:
            _WITNESS_SCAN_LOGGED.clear()
        _WITNESS_SCAN_LOGGED[source_rid] = reason
        logger.warning("见证补扫未发起（零副作用）: source=%s reason=%s", source_rid, reason)

    @staticmethod
    def _witness_card_pending(records: list[dict], envelope_name: str) -> bool:
        """本进程签名的待审见证卡是否已引用这份信封（幂等判据：只读、不抢锁、不重写账本）。"""
        return any(
            isinstance(r, dict) and not isinstance(r, _ForeignRecord)
            and r.get("status") == "pending" and r.get("request_kind") == WITNESS_KIND
            and str((r.get("host_witness") or {}).get("envelope_name") or "") == envelope_name
            for r in records
        )

    def scan_witness_requests(
        self, *, limit: int = WITNESS_SCAN_LIMIT, refresh_s: float = WITNESS_SCAN_REFRESH_S,
        trust_root: str | Path | None = None,
    ) -> dict:
        """有界幂等见证补扫（仅审批进程；只发起待审卡，绝不签发凭证）。

        对每张「他进程签名、pending、verify_receipt」来源卡（新→旧，至多 limit 张）：
          · 信任根里尚无其信封 → 发布/刷新「待见证请求」（按 refresh_s 节流；R6 阻断不发布）；
          · 已有信封 → originate_witnessed_verify 逐项复核后由本进程发起新卡（每份信封至多一张）。
        任何单卡失败只计入 summary["held"]（有界原因码），零副作用、不向调用方抛异常；
        信任根未安装/不可信时整轮 inert。本方法不写 verify_receipts.jsonl 与审查义务账本。
        """
        summary: dict[str, Any] = {
            "trust_root": "", "scanned": 0, "published": [], "originated": [], "held": [],
        }
        root = WITNESS_TRUST_ROOT if trust_root is None else Path(trust_root)
        try:
            _witness_trusted_dir(root, WITNESS_TRUST_UID)
            _witness_trusted_dir(root / "trust", WITNESS_TRUST_UID)
            _witness_trusted_dir(root / "receipts", WITNESS_RECEIPTS_UID)
        except WitnessError as exc:
            summary["trust_root"] = exc.reason_code
            return summary
        clock = time.monotonic()
        records = self._load()
        for record in reversed(records):
            if summary["scanned"] >= max(0, int(limit)):
                break
            if not (
                isinstance(record, _ForeignRecord) and record.get("status") == "pending"
                and record.get("request_kind") == "verify_receipt"
            ):
                continue
            rid = str(record.get("id") or "")
            name = witness_envelope_name(
                witness_record_digest(record._disk_rec), _WITNESS_PROCESS_NONCE,
            )
            if self._witness_card_pending(records, name):
                continue  # 该信封的待审卡已在：不重复发起（不抢锁、不重写账本），也不占单次上限
            summary["scanned"] += 1
            try:
                try:
                    load_witness_envelope(name, trust_root=trust_root)
                except WitnessError as exc:
                    if exc.reason_code != "witness_store_unavailable":
                        raise  # 信封在但不被信任根接受：不发布请求，按原因码 held
                    summary["published"] += self._publish_witness_request(rid, name, clock, refresh_s)
                    continue
                card = self.originate_witnessed_verify(
                    source_rid=rid, witness_name=name, trust_root=trust_root,
                )
                summary["originated"].append(str(card.get("id") or ""))
                _WITNESS_SCAN_LOGGED.pop(rid, None)
            except (WitnessError, OSError, ValueError, RuntimeError) as exc:
                code = str(getattr(exc, "reason_code", "") or type(exc).__name__)
                summary["held"].append({"source_request_id": rid, "reason": code})
                self._log_witness_held(rid, code)
        return summary

    def originate_witnessed_verify(
        self, *, source_rid: str, witness_name: str, trust_root: str | Path | None = None,
    ) -> dict:
        """仅审批进程调用：外进程 verify_receipt 卡（不可信输入）+ 有效见证信封 → 本进程签发新卡。

        旧卡原样保留且继续被 decide/consume 拒绝（P0-5 防线不变）。新卡不铸通用令牌，
        批准只能走 Host 签发回调（见 _decide_witnessed）。每份信封至多一张新卡：
        待审则幂等返回，已有决定即拒绝（单次认领）。拒绝一律抛 WitnessError、零副作用。
        """
        public, raw = load_witness_envelope(witness_name, trust_root=trust_root)
        envelope_sha = hashlib.sha256(raw).hexdigest()
        audit_dir = self._path.parent
        created: dict | None = None

        def _fn(records: list[dict]) -> list[dict]:
            nonlocal created
            for r in records:
                prior = r.get("host_witness") if isinstance(r, dict) else None
                if (
                    isinstance(prior, dict) and not isinstance(r, _ForeignRecord)
                    and prior.get("envelope_sha256") == envelope_sha
                ):
                    if r.get("status") == "pending":
                        created = r  # 同一信封幂等：返回已发起的待审卡
                        return records
                    raise WitnessError("witness_already_claimed")
            source = self._witness_source(source_rid)
            facts = _witness_facts(source, source_rid=source_rid, audit_dir=audit_dir)
            payload = verify_witness_envelope(
                raw, public_key_pem=public, expected=facts,
                target_nonce=_WITNESS_PROCESS_NONCE,
                not_before=_WITNESS_PROCESS_STARTED_AT, now_epoch=time.time(),
            )
            self._witness_unblocked(facts, audit_dir)
            now = system_local_now()
            host = {k: v for k, v in source["host_request"].items() if str(k).startswith("host_")}
            host.update({
                "host_approval_created_at": now.isoformat(timespec="seconds"),
                # 审批窗口取信封截止（≤900 秒），严于普通 verify_receipt 的 3600 秒。
                "host_approval_expires_at": datetime.fromtimestamp(
                    payload["expires_at"], tz=now.tzinfo,
                ).isoformat(timespec="seconds"),
            })
            command = str(source.get("command") or "")
            managed_wait = _witness_source_managed_wait(source, facts)
            rec = {
                "id": "ESC-" + now.strftime("%Y%m%d") + "-" + secrets.token_hex(4),
                "tool_name": str(source.get("tool_name") or "verify_receipt_issue"),
                "command": command,
                "command_sha256": str(source.get("command_sha256") or ""),
                "command_len": int(source.get("command_len") or len(command)),
                "justification": (
                    f"【Web 宿主见证再发起】原申请 {source_rid} 由其他进程签名发起，本面板无法验证其来源；"
                    "本卡由 Web 审批进程依据既有独立 Host 见证信封重新发起，来源绑定已逐项对照 "
                    "Lane 账本、实时 git 事实与审查义务账本。以下为原申请说明：\n"
                    + str(source.get("justification") or "")
                )[:2000],
                "session_id": facts["owner_session_id"], "origin_run_generation": "",
                "origin_goal_id": facts["goal_id"],
                "origin_goal_generation": str(source.get("origin_goal_generation") or ""),
                # 继承受管等待绑定时对齐到其 workspace（approval_resume_active 逐项相等前提）
                "origin_workspace": (
                    managed_wait["workspace"] if managed_wait is not None else facts["worktree"]
                ),
                "requested_by": WITNESS_ORIGINATOR, "status": "pending", "created_at": _now(),
                "decided_at": "", "consumed_at": "", "decided_by": "", "decision_note": "",
                "token": "", "token_expires_at": "",
                "request_kind": WITNESS_KIND, "host_request": host,
                "host_witness": {
                    "envelope_sha256": envelope_sha, "envelope_name": witness_name,
                    "source_request_id": source_rid,
                    "source_record_sha256": facts["source_record_sha256"],
                    "checked_at": payload["checked_at"], "expires_at": payload["expires_at"],
                    "target_process_nonce": _WITNESS_PROCESS_NONCE,
                    "frozen_diff_sha256": facts["frozen_diff_sha256"],
                },
            }
            if managed_wait is not None:
                # P0-1：来源卡的受管等待绑定随见证卡继承 → 批准后 existing resume 路径可唤醒 owner。
                rec["managed_wait"] = managed_wait
            records.append(rec)
            created = rec
            self._log("request_originated", rec, {
                "via": WITNESS_ORIGINATOR, "source_request_id": source_rid,
                "envelope_sha256": envelope_sha,
            })
            return records

        self._mutate(_fn)
        return _public(created or {})

    def revalidate_witness(self, rec: dict, *, trust_root: str | Path | None = None) -> dict:
        """只读复核一张见证卡：信封、来源卡、Lane 账本、实时 git 事实与 R6 义务全部仍然成立。

        发起到人工批准之间的任何漂移（信封过期/被替换、来源卡变化、Lane 或工作树变化、
        出现阻断性审查义务、审批进程已更换）一律 WitnessError。返回已核验的绑定事实。
        """
        witness, request = rec.get("host_witness"), rec.get("host_request")
        if (
            rec.get("request_kind") != WITNESS_KIND
            or not isinstance(witness, dict) or not isinstance(request, dict)
        ):
            raise WitnessError("witness_card_malformed")
        if witness.get("target_process_nonce") != _WITNESS_PROCESS_NONCE:
            raise WitnessError("witness_process_changed")
        public, raw = load_witness_envelope(
            str(witness.get("envelope_name") or ""), trust_root=trust_root,
        )
        if hashlib.sha256(raw).hexdigest() != witness.get("envelope_sha256"):
            raise WitnessError("witness_envelope_changed")
        source_id = str(witness.get("source_request_id") or "")
        source = self._witness_source(source_id)
        if witness_record_digest(source._disk_rec) != witness.get("source_record_sha256"):
            raise WitnessError("source_request_changed")
        facts = _witness_facts(source, source_rid=source_id, audit_dir=self._path.parent)
        payload = verify_witness_envelope(
            raw, public_key_pem=public, expected=facts,
            target_nonce=_WITNESS_PROCESS_NONCE,
            not_before=_WITNESS_PROCESS_STARTED_AT, now_epoch=time.time(),
        )
        if (
            payload["checked_at"] != witness.get("checked_at")
            or payload["expires_at"] != witness.get("expires_at")
            or facts["frozen_diff_sha256"] != witness.get("frozen_diff_sha256")
            or any(request.get(k) != facts[v] for k, v in (
                ("host_lane_id", "lane_id"), ("host_base_sha", "base_sha"),
                ("host_head_sha", "head_sha"), ("host_child_id", "child_id"),
                ("host_review_sha256", "review_sha256"),
                ("host_reviewer_model", "reviewer_model"), ("host_scope", "scope"),
            ))
        ):
            raise WitnessError("witness_card_binding_changed")
        self._witness_unblocked(facts, self._path.parent)
        return facts

    def _decide_witnessed(
        self, r: dict, decided_by: str, channel: str, note: str,
        issue_verify: Callable[[dict], str] | None,
    ) -> str | None:
        """见证卡的批准（仅在 decide 的同一把锁内调用）；返回拒绝原因，None = 已批准落库。

        仅已登录浏览器会话（web_session）+ Host 签发回调可用；批准前在锁内重新复核
        信封与全部绑定（revalidate_witness），再交 HostVerifyAuthority.issue 签发。
        不铸通用令牌；拒绝方向零副作用（签发材料不成立时与 verify_receipt 同语义落终态）。
        """
        if channel != "web_session" or not decided_by.startswith("web:session:"):
            return "human_auth_required"
        if issue_verify is None:
            return "verify_receipt_requires_host_issuer"
        try:
            self.revalidate_witness(r)
            receipt = issue_verify(dict(r))
        except IssueVerifyError as exc:
            return self._settle_rejected_issue(
                r, exc, decision="approved", decided_by=decided_by,
                channel=channel, note=note,
            )
        if not receipt:
            raise ValueError("host verify issuer returned empty receipt_id")
        r.update({
            "status": "approved", "decided_at": _now(), "decided_by": decided_by,
            "decision_channel": channel, "decision_note": note[:1000],
            "token": "", "token_expires_at": "", "verify_receipt_id": receipt,
        })
        self._log("decided", r, {
            "decision": "approved", "note": note[:300], "decided_by": decided_by,
            "channel": channel, "via": WITNESS_ORIGINATOR,
        })
        return None

    # ── 扩展见证（P0-1 第二步）：CLI 普通提权申请（command / host_grant）跨进程验签桥 ──
    def _write_witness_request(
        self, directory_name: str, envelope_name: str, raw: bytes,
    ) -> bool:
        """原子写未签名「待见证请求」；内容未变返回 False（不重写、不重复记审计）。"""
        directory = self._path.parent / directory_name
        directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise WitnessError("witness_request_dir_untrusted")
        path = directory / (envelope_name[: -len(".json")] + ".request.json")
        try:
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise WitnessError("witness_request_file_untrusted")
            if path.is_file() and path.read_bytes() == raw:
                return False
        except OSError as exc:
            raise WitnessError("witness_request_file_untrusted") from exc
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return True

    def _escalation_witness_source(self, source_rid: str) -> _ForeignRecord:
        """来源卡必须是**他进程签名**的 pending command/host_grant 申请。"""
        source = next(
            (r for r in self._load() if isinstance(r, dict) and r.get("id") == source_rid),
            None,
        )
        if source is None:
            raise WitnessError("source_request_not_found")
        if not isinstance(source, _ForeignRecord):
            raise WitnessError("source_not_foreign_signed")
        if source.get("request_kind") not in ESCALATION_WITNESS_KINDS:
            raise WitnessError("source_request_kind_unsupported")
        if source.get("status") != "pending":
            raise WitnessError("source_request_not_pending")
        return source

    def _escalation_witness_request(self, source_rid: str) -> tuple[dict, dict]:
        facts = _escalation_source_facts(
            self._escalation_witness_source(source_rid), source_rid=source_rid,
        )
        return facts, {
            "type": ESCALATION_WITNESS_ENVELOPE_TYPE, "repo": WITNESS_REPO,
            "scope": ESCALATION_WITNESS_SCOPE, **facts,
            "target_process_nonce": _WITNESS_PROCESS_NONCE,
            "envelope_name": escalation_witness_name(
                facts["source_record_sha256"], _WITNESS_PROCESS_NONCE,
            ),
            "note": "未签名请求：不含任何授权。须由运营者经既有独立 Host 见证签发端核对后签发。",
        }

    def escalation_witness_request(self, source_rid: str) -> dict:
        """只读：为外进程 pending command/host_grant 卡导出「待见证」请求（未签名、非授权）。"""
        return self._escalation_witness_request(source_rid)[1]

    def _escalation_witness_request_path(self, envelope_name: str) -> Path:
        return (self._path.parent / ESCALATION_WITNESS_REQUEST_DIRNAME
                / (envelope_name[: -len(".json")] + ".request.json"))

    def publish_escalation_witness_request(self, source_rid: str) -> dict:
        """把扩展见证「待见证请求」原子写入审计目录（未签名、非授权、不参与任何判定）。"""
        facts, request = self._escalation_witness_request(source_rid)
        raw = json.dumps(request, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
        if self._write_witness_request(
            ESCALATION_WITNESS_REQUEST_DIRNAME, str(request["envelope_name"]), raw,
        ):
            self._log("witness_request_published", {
                "id": source_rid, "tool_name": facts["tool_name"],
                "command_sha256": facts["source_record_sha256"], "status": "witness_request",
            }, {"envelope_name": request["envelope_name"], "scope": ESCALATION_WITNESS_SCOPE})
        return request

    def _publish_escalation_witness_request(
        self, source_rid: str, envelope_name: str, clock: float, refresh_s: float,
    ) -> list[str]:
        """节流发布扩展见证请求：refresh_s 窗口内不重复评估；已发布文件被删则立即重发。"""
        path = self._escalation_witness_request_path(envelope_name)
        last = _ESCALATION_WITNESS_SCAN_ATTEMPTS.get(source_rid)
        if (last is not None and clock - last[0] < max(0.0, float(refresh_s))
                and (not last[1] or (path.is_file() and not path.is_symlink()))):
            return []
        if len(_ESCALATION_WITNESS_SCAN_ATTEMPTS) >= 256:
            _ESCALATION_WITNESS_SCAN_ATTEMPTS.clear()
        _ESCALATION_WITNESS_SCAN_ATTEMPTS[source_rid] = (clock, False)
        self.publish_escalation_witness_request(source_rid)
        _ESCALATION_WITNESS_SCAN_ATTEMPTS[source_rid] = (clock, True)
        return [source_rid]

    @staticmethod
    def _log_escalation_witness_held(source_rid: str, reason: str) -> None:
        if _ESCALATION_WITNESS_SCAN_LOGGED.get(source_rid) == reason:
            return
        if len(_ESCALATION_WITNESS_SCAN_LOGGED) >= 256:
            _ESCALATION_WITNESS_SCAN_LOGGED.clear()
        _ESCALATION_WITNESS_SCAN_LOGGED[source_rid] = reason
        logger.warning("扩展见证补扫未发起（零副作用）: source=%s reason=%s", source_rid, reason)

    @staticmethod
    def _escalation_witness_card_pending(
        records: list[dict], source_rid: str, envelope_name: str,
    ) -> bool:
        """同一来源卡已有待审扩展见证卡（同信封幂等；换信封也不重复发卡）。"""
        for r in records:
            if not (
                isinstance(r, dict) and not isinstance(r, _ForeignRecord)
                and r.get("status") == "pending" and _is_escalation_witness_card(r)
            ):
                continue
            witness = r.get("host_witness") or {}
            if (str(witness.get("source_request_id") or "") == source_rid
                    or str(witness.get("envelope_name") or "") == envelope_name):
                return True
        return False

    def scan_escalation_witness_requests(
        self, *, limit: int = WITNESS_SCAN_LIMIT, refresh_s: float = WITNESS_SCAN_REFRESH_S,
        trust_root: str | Path | None = None,
    ) -> dict:
        """有界幂等扩展见证补扫（仅审批进程；只发起待审卡，绝不签发凭证）。

        对每张「他进程签名、pending、command/host_grant」来源卡（新→旧，至多 limit 张）：
          · 信任根里尚无其信封 → 发布/刷新「待见证请求」（refresh_s 节流）；
          · 已有信封 → originate_witnessed_escalation 逐项复核后由本进程发起同 kind 新卡。
        任何单卡失败只计入 summary["held"]（有界原因码），零副作用；信任根未安装/不可信
        时整轮 inert。本方法不写 verify_receipts.jsonl、不写 grant、不铸令牌。
        """
        summary: dict[str, Any] = {
            "trust_root": "", "scanned": 0, "published": [], "originated": [], "held": [],
        }
        root = WITNESS_TRUST_ROOT if trust_root is None else Path(trust_root)
        try:
            _witness_trusted_dir(root, WITNESS_TRUST_UID)
            _witness_trusted_dir(root / "trust", WITNESS_TRUST_UID)
            _witness_trusted_dir(root / "receipts", WITNESS_RECEIPTS_UID)
        except WitnessError as exc:
            summary["trust_root"] = exc.reason_code
            return summary
        clock = time.monotonic()
        records = self._load()
        for record in reversed(records):
            if summary["scanned"] >= max(0, int(limit)):
                break
            if not (
                isinstance(record, _ForeignRecord) and record.get("status") == "pending"
                and record.get("request_kind") in ESCALATION_WITNESS_KINDS
            ):
                continue
            rid = str(record.get("id") or "")
            name = escalation_witness_name(
                witness_record_digest(record._disk_rec), _WITNESS_PROCESS_NONCE,
            )
            if self._escalation_witness_card_pending(records, rid, name):
                continue  # 该来源卡的待审扩展见证卡已在：不重复发起、不占单次上限
            summary["scanned"] += 1
            try:
                try:
                    load_witness_envelope(
                        name, trust_root=trust_root, pattern=ESCALATION_WITNESS_NAME_RE,
                    )
                except WitnessError as exc:
                    if exc.reason_code != "witness_store_unavailable":
                        raise  # 信封在但不被信任根接受：不发布请求，按原因码 held
                    summary["published"] += self._publish_escalation_witness_request(
                        rid, name, clock, refresh_s,
                    )
                    continue
                card = self.originate_witnessed_escalation(
                    source_rid=rid, witness_name=name, trust_root=trust_root,
                )
                summary["originated"].append(str(card.get("id") or ""))
                _ESCALATION_WITNESS_SCAN_LOGGED.pop(rid, None)
            except (WitnessError, OSError, ValueError, RuntimeError) as exc:
                code = str(getattr(exc, "reason_code", "") or type(exc).__name__)
                summary["held"].append({"source_request_id": rid, "reason": code})
                self._log_escalation_witness_held(rid, code)
        return summary

    def originate_witnessed_escalation(
        self, *, source_rid: str, witness_name: str, trust_root: str | Path | None = None,
    ) -> dict:
        """仅审批进程调用：外进程 pending command/host_grant 卡 + 有效扩展见证信封 → 本进程新卡。

        旧卡原样保留并继续被 decide/consume 拒绝（P0-5 防线不变）；新卡 request_kind 与来源卡
        相同、由本进程签名，进入既有待审队列/弹窗与令牌铸造路径。每份信封至多一张新卡；
        同一来源卡已有待审扩展见证卡时不再发第二张。拒绝一律抛 WitnessError、零副作用。
        """
        public, raw = load_witness_envelope(
            witness_name, trust_root=trust_root, pattern=ESCALATION_WITNESS_NAME_RE,
        )
        envelope_sha = hashlib.sha256(raw).hexdigest()
        created: dict | None = None

        def _fn(records: list[dict]) -> list[dict]:
            nonlocal created
            for r in records:
                if isinstance(r, _ForeignRecord):
                    continue
                prior = r.get("host_witness") if isinstance(r, dict) else None
                if isinstance(prior, dict) and prior.get("envelope_sha256") == envelope_sha:
                    if r.get("status") == "pending":
                        created = r  # 同一信封幂等：返回已发起的待审卡
                        return records
                    raise WitnessError("witness_already_claimed")
                if (
                    isinstance(r, dict) and r.get("status") == "pending"
                    and _is_escalation_witness_card(r)
                    and str((r.get("host_witness") or {}).get("source_request_id") or "") == source_rid
                ):
                    raise WitnessError("witness_source_already_pending")
            source = self._escalation_witness_source(source_rid)
            facts = _escalation_source_facts(source, source_rid=source_rid)
            payload = verify_escalation_witness_envelope(
                raw, public_key_pem=public, expected=facts,
                target_nonce=_WITNESS_PROCESS_NONCE,
                not_before=_WITNESS_PROCESS_STARTED_AT, now_epoch=time.time(),
            )
            managed_wait = _witness_source_managed_wait(
                source, {"goal_id": facts["origin_goal_id"]},
            )
            now = system_local_now()
            command = str(source.get("command") or "")
            rec = {
                "id": "ESC-" + now.strftime("%Y%m%d") + "-" + secrets.token_hex(4),
                "tool_name": facts["tool_name"], "command": command,
                "command_sha256": facts["command_sha256"], "command_len": facts["command_len"],
                "justification": (
                    f"【Web 宿主见证再发起】原申请 {source_rid} 由其他进程签名发起，本面板无法验证其来源；"
                    "本卡由 Web 审批进程依据独立 Host 扩展见证信封重新发起，来源记录摘要与命令绑定已逐项复核。"
                    "以下为原申请说明：\n" + str(source.get("justification") or "")
                )[:2000],
                "session_id": facts["session_id"],
                "origin_run_generation": str(source.get("origin_run_generation") or ""),
                "origin_goal_id": facts["origin_goal_id"],
                "origin_goal_generation": facts["origin_goal_generation"],
                "origin_workspace": facts["origin_workspace"],
                "requested_by": ESCALATION_WITNESS_ORIGINATOR, "status": "pending",
                "created_at": _now(), "decided_at": "", "consumed_at": "", "decided_by": "",
                "decision_note": "", "token": "", "token_expires_at": "",
                "request_kind": facts["request_kind"],
                "host_witness": {
                    "envelope_sha256": envelope_sha, "envelope_name": witness_name,
                    "source_request_id": source_rid,
                    "source_record_sha256": facts["source_record_sha256"],
                    "source_kind": facts["request_kind"],
                    "host_request_sha256": facts["host_request_sha256"],
                    "checked_at": payload["checked_at"], "expires_at": payload["expires_at"],
                    "target_process_nonce": _WITNESS_PROCESS_NONCE,
                },
            }
            if facts["request_kind"] == "host_grant":
                rec["host_request"] = dict(source["host_request"])
            if managed_wait is not None:
                rec["managed_wait"] = managed_wait
            records.append(rec)
            created = rec
            self._log("request_originated", rec, {
                "via": ESCALATION_WITNESS_ORIGINATOR, "source_request_id": source_rid,
                "envelope_sha256": envelope_sha,
            })
            return records

        self._mutate(_fn)
        return _public(created or {})

    def revalidate_escalation_witness(
        self, rec: dict, *, trust_root: str | Path | None = None,
    ) -> dict:
        """只读复核一张扩展见证卡：信封/来源卡/命令绑定/审批进程仍成立；任一漂移即 WitnessError。"""
        witness = rec.get("host_witness")
        kind = rec.get("request_kind")
        if (
            kind not in ESCALATION_WITNESS_KINDS
            or rec.get("requested_by") != ESCALATION_WITNESS_ORIGINATOR
            or not isinstance(witness, dict)
        ):
            raise WitnessError("witness_card_malformed")
        if witness.get("target_process_nonce") != _WITNESS_PROCESS_NONCE:
            raise WitnessError("witness_process_changed")
        public, raw = load_witness_envelope(
            str(witness.get("envelope_name") or ""), trust_root=trust_root,
            pattern=ESCALATION_WITNESS_NAME_RE,
        )
        if hashlib.sha256(raw).hexdigest() != witness.get("envelope_sha256"):
            raise WitnessError("witness_envelope_changed")
        source_id = str(witness.get("source_request_id") or "")
        source = self._escalation_witness_source(source_id)
        if witness_record_digest(source._disk_rec) != witness.get("source_record_sha256"):
            raise WitnessError("source_request_changed")
        facts = _escalation_source_facts(source, source_rid=source_id)
        payload = verify_escalation_witness_envelope(
            raw, public_key_pem=public, expected=facts,
            target_nonce=_WITNESS_PROCESS_NONCE,
            not_before=_WITNESS_PROCESS_STARTED_AT, now_epoch=time.time(),
        )
        host_request = rec.get("host_request")
        host_sha = witness_value_digest(host_request) if isinstance(host_request, dict) else ""
        command = str(rec.get("command") or "")
        if (
            payload["checked_at"] != witness.get("checked_at")
            or payload["expires_at"] != witness.get("expires_at")
            or facts["request_kind"] != kind
            or facts["tool_name"] != rec.get("tool_name")
            or facts["command_sha256"] != rec.get("command_sha256")
            or facts["command_len"] != rec.get("command_len")
            or hashlib.sha256(command.encode("utf-8")).hexdigest() != facts["command_sha256"]
            or facts["session_id"] != rec.get("session_id")
            or facts["origin_goal_id"] != rec.get("origin_goal_id")
            or facts["origin_goal_generation"] != rec.get("origin_goal_generation")
            or facts["origin_workspace"] != rec.get("origin_workspace")
            or host_sha != facts["host_request_sha256"]
        ):
            raise WitnessError("witness_card_binding_changed")
        return facts

    def _witnessed_escalation_alias(self, rid: str) -> dict | None:
        """审批进程内：外进程来源 id → 本进程签发的扩展见证卡（同一命令/会话/来源摘要）。

        仅当来源卡仍是 pending 他进程签名、其磁盘摘要与见证绑定逐字节一致、且见证卡为
        本进程签名（非 _ForeignRecord）时返回；用于 `wait_for_decision` 让 owner 会话用
        原 request_id 无缝读到本进程批准后的新卡。CLI 等其它进程无本进程见证卡，恒不命中。
        """
        records = self._load()
        target = next((r for r in records if r.get("id") == rid), None)
        if not isinstance(target, _ForeignRecord) or target.get("status") != "pending":
            return None
        digest = witness_record_digest(target._disk_rec)
        for r in records:
            if isinstance(r, _ForeignRecord) or r.get("id") == rid:
                continue
            witness = r.get("host_witness") if isinstance(r, dict) else None
            if (
                isinstance(witness, dict) and _is_escalation_witness_card(r)
                and witness.get("source_request_id") == rid
                and witness.get("source_record_sha256") == digest
                and r.get("command_sha256") == target.get("command_sha256")
                and r.get("session_id") == target.get("session_id")
                and r.get("status") in ("pending", "approved")
            ):
                return r
        return None



# ── HostCapabilityGrant（DESIGN-20261107 §6.2/§6.2.1/§6.3）─────────────────
# 独立于 EscalationStore 的宿主能力授权：精确绑定 canonical path + 操作 +
# 工具 + 会话；磁盘持久化（单条一文件 + append-only 索引 + 审计哈希链）；
# fail-closed 安全校验（O_NOFOLLOW / 属主 / 权限），不"顺手修复后放行"。
# Host grant 不能突破父会话 write-scope（§6.3-9）；本模块只裁决 grant 本身。

GRANT_SCHEMA = "lfl.host-capability-grant/v1"
_GRANT_OPERATIONS = frozenset({"read", "write", "create", "delete"})
_GRANT_AUDIT_EVENTS = frozenset(
    {"issue", "consume", "deny", "expire", "revoke", "error"}
)
_GRANT_ID_RE = re.compile(r"[0-9a-f]{24}\Z")
_GRANT_UNSAFE_PATH_CHARS = re.compile(r"[*?\[\]]")


class HostGrantError(Exception):
    """有界 reason（invalid_path / invalid_grant / grant_store_insecure /
    audit_chain_broken / store_io_failed）。"""


# ── P0-1（2026-11-14，独立 Reviewer P0）: 授权记录 MAC 防线 ──
# 威胁：bwrap --bind workdir workdir 下同 UID 模型可写工作区内任何路径；
# 生产 LFL_DATA_DIR 曾位于 workspace 内 → grants/audit 可被模型改写，
# 伪造 status=approved + 自洽 request_binding 的 JSON 即可获得无人工审批
# 的宿主文件 read/write bind。对策（防线 A）：签发方（web 审批端点）与
# 消费方（execute_command）同进程共享**进程内随机** HMAC 密钥；grant 与
# 审计链全部带 MAC，缺签/错签/篡改/重放一律拒绝。密钥不落盘、不进 env、
# 不写日志、不传子进程；服务重启即换钥——旧 grant 失效，需重新人工审批
# （与 EscalationStore P0-5 的同进程部署契约一致；跨进程签发的记录消费
# 端验签失败并明确拒绝，不静默放行）。
_GRANT_SIGNING_KEY = secrets.token_bytes(32)
_GRANT_KEY_ID = hashlib.sha256(
    b"lfl.host_grant.key_id.v1" + _GRANT_SIGNING_KEY
).hexdigest()[:16]
_GRANT_MAC_DOMAIN = b"lfl.host_grant.mac.v1"
_GRANT_AUDIT_DOMAIN = b"lfl.host_grant.audit.v1"


def _grant_record_mac(record: dict) -> str:
    """grant 文件 MAC（覆盖含 key_id 在内的全部字段；'mac' 自身除外）。"""
    payload = {k: v for k, v in record.items() if k != "mac"}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":")).encode()
    return hmac.new(
        _GRANT_SIGNING_KEY, _GRANT_MAC_DOMAIN + b"\x00" + raw, hashlib.sha256
    ).hexdigest()


def _grant_sig_ok(record: dict) -> bool:
    """验签（fail-closed）：无 mac / key_id 不是本进程 / HMAC 不符 → False。"""
    if not isinstance(record, dict):
        return False
    mac = str(record.get("mac") or "")
    if not mac or str(record.get("key_id") or "") != _GRANT_KEY_ID:
        return False
    try:
        return hmac.compare_digest(mac, _grant_record_mac(record))
    except (TypeError, ValueError):
        return False


def _grant_line_hash(record: dict, prev: str = "") -> str:
    """审计链链接 MAC（P0-1）：HMAC(prev ‖ record)——无密钥者无法重算链。"""
    payload = {k: v for k, v in record.items() if k not in ("prev_hash", "mac")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":")).encode()
    return hmac.new(
        _GRANT_SIGNING_KEY,
        _GRANT_AUDIT_DOMAIN + b"\x00" + prev.encode("utf-8") + b"\x00" + raw,
        hashlib.sha256,
    ).hexdigest()


class HostCapabilityGrantStore:
    """``<home>/grants`` 布局的宿主能力授权 store（§6.2.1）。

    - ``grants/<grant_id>.json`` 单条一文件（0600，原子写 + fsync + 目录 fsync）。
    - ``grants/audit.jsonl`` append-only 审计，``prev_hash`` 串成哈希链；
      链断 → ``audit_chain_broken``，停止签发新 grant。
    - 消费（consume）用 flock + 写前重读 version（CAS），两进程并发消费同一
      grant 只有一个成功，后到者 ``deny(consumed)``。
    - 过期由读取方判定（check/consume 时比对 ``expires_at``），无清理定时器。
    - 授权以磁盘为准：每次判定重读 grant 文件并复核 canonical path。
    """

    def __init__(self, home: str | Path) -> None:
        self._home = Path(home).expanduser()
        self._grants_dir = self._home / "grants"
        self._audit_path = self._grants_dir / "audit.jsonl"
        self._index_path = self._grants_dir / "index.jsonl"
        self._proc_lock = threading.Lock()

    # ── 布局与安全基线 ────────────────────────────────────────────────

    def _ensure_layout(self) -> None:
        if self._home.exists() and self._home.is_symlink():
            raise HostGrantError("grant_store_insecure: home is a symlink")
        self._grants_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = stat.S_IMODE(self._grants_dir.stat().st_mode)
        if mode & 0o077:
            raise HostGrantError(
                f"grant_store_insecure: grants dir mode {oct(mode)}"
            )

    def _open_private(self, path: Path, flags: int) -> int:
        """O_NOFOLLOW 打开 + fstat 属主/权限复核；不满足即拒绝，不修复。"""
        try:
            fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
        except OSError as exc:
            raise HostGrantError(f"grant_store_insecure: cannot open {path.name}") from exc
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid():
                raise HostGrantError(
                    f"grant_store_insecure: owner mismatch on {path.name}"
                )
            if stat.S_ISLNK(info.st_mode) or not (
                stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)
            ):
                raise HostGrantError(
                    f"grant_store_insecure: non-regular file {path.name}"
                )
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise HostGrantError(
                    f"grant_store_insecure: mode {oct(stat.S_IMODE(info.st_mode))} on {path.name}"
                )
        except HostGrantError:
            os.close(fd)
            raise
        except OSError as exc:
            os.close(fd)
            raise HostGrantError("grant_store_insecure: fstat failed") from exc
        return fd

    def _audit_records(self) -> list[dict] | None:
        """读 audit 链全部记录（经 _open_private 安全基线）。

        不可读/含不可解析行 → None（fail-closed，不区分原因）。
        """
        try:
            fd = self._open_private(self._audit_path, os.O_RDONLY)
        except HostGrantError:
            return None
        out: list[dict] = []
        try:
            with os.fdopen(fd, "r", encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        return None
                    out.append(record)
            return out
        except OSError:
            return None

    def _audit_chain_state(self) -> str:
        """链状态（P0-1）：absent / current / stale_epoch / broken。

        - stale_epoch: 首行 epoch_start 且 key_id 非本进程——旧密钥 epoch 的
          链；本进程无旧密钥无法验证其完整性，按 epoch 语义在下次 append 前
          归档保留证据、开新链（_rotate_stale_audit）。攻击者伪造"旧链"最多
          触发归档换链，无法获得任何有效签名（grant MAC 独立校验）。
        - broken: 同 epoch 篡改（prev/mac 链不符）或 legacy 无 MAC 格式 →
          停止签发（audit_chain_broken），需人工清理后恢复。
        """
        if not self._audit_path.exists():
            return "absent"
        records = self._audit_records()
        if records is None or not records:
            return "broken"
        first = records[0] if isinstance(records[0], dict) else {}
        first_key = str(first.get("key_id") or "")
        if (
            first.get("event") == "epoch_start"
            and first_key
            and first_key != _GRANT_KEY_ID
        ):
            return "stale_epoch"
        prev = ""
        for record in records:
            if not isinstance(record, dict):
                return "broken"
            mac = str(record.get("mac") or "")
            if (
                record.get("prev_hash") != prev
                or mac != _grant_line_hash(record, prev)
            ):
                return "broken"
            prev = mac
        return "current"

    def _audit_chain_intact(self) -> bool:
        # stale_epoch 视为完整：append 时自动归档旧链并开新链（重启后
        # 审批流仍可用；旧 grant 仍因 MAC 失配被消费侧拒绝）。
        return self._audit_chain_state() in ("absent", "current", "stale_epoch")

    def _rotate_stale_audit(self) -> None:
        """旧 epoch 审计链归档（rename 保留证据，权限随 inode 保持 0600）。"""
        records = self._audit_records() or []
        first = records[0] if records and isinstance(records[0], dict) else {}
        old_key = str(first.get("key_id") or "unknown")
        n = 0
        while True:
            dest = self._grants_dir / f"audit.{old_key}.{n}.jsonl"
            if not dest.exists():
                break
            n += 1
        os.replace(self._audit_path, dest)

    def _last_audit_prev(self) -> str:
        records = self._audit_records()
        if not records:
            return ""
        prev = ""
        for record in records:
            if not isinstance(record, dict):
                return ""
            mac = str(record.get("mac") or "")
            if (
                record.get("prev_hash") != prev
                or mac != _grant_line_hash(record, prev)
            ):
                return ""  # 链不完整：由 _audit_chain_intact/_append_audit 把关
            prev = mac
        return prev

    def _append_audit(self, event: str, grant: dict, reason: str = "") -> None:
        assert event in _GRANT_AUDIT_EVENTS
        state = self._audit_chain_state()
        if state == "stale_epoch":
            self._rotate_stale_audit()
            state = "absent"
        elif state == "broken":
            raise HostGrantError("audit_chain_broken: refusing to append")
        if state == "absent" and not self._audit_path.exists():
            # 新链根：epoch_start 绑定本进程 key_id（P0-1），MAC 链自此起算。
            head = {
                "ts": _now(),
                "event": "epoch_start",
                "grant_id": "",
                "key_id": _GRANT_KEY_ID,
                "reason": "",
            }
            head["prev_hash"] = ""
            head["mac"] = _grant_line_hash(head, "")
            fd = self._open_private(
                self._audit_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND
            )
            try:
                os.write(
                    fd,
                    (json.dumps(head, ensure_ascii=False, sort_keys=True) + "\n").encode(),
                )
                os.fsync(fd)
            finally:
                os.close(fd)
        prev = self._last_audit_prev()
        fd = self._open_private(
            self._audit_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND
        )
        try:
            record = {
                "grant_id": grant.get("grant_id", ""),
                "event": event,
                "tool": grant.get("tool_name", ""),
                "canonical_path": grant.get("canonical_path", ""),
                "operation": grant.get("operation", ""),
                "session_id": grant.get("requester_session_id", ""),
                "ts": _now(),
                "reason": reason,
                "key_id": _GRANT_KEY_ID,
            }
            record["prev_hash"] = prev
            record["mac"] = _grant_line_hash(record, prev)
            line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
            os.write(fd, line.encode())
            os.fsync(fd)
        finally:
            os.close(fd)

    def _append_audit_safe(self, event: str, grant: dict, reason: str = "") -> None:
        with contextlib.suppress(HostGrantError):
            self._append_audit(event, grant, reason)

    def _append_index(self, grant: dict) -> None:
        fd = self._open_private(
            self._index_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND
        )
        try:
            digest = {
                "grant_id": grant["grant_id"],
                "tool_name": grant["tool_name"],
                "operation": grant["operation"],
                "canonical_path": grant["canonical_path"],
                "expires_at": grant["expires_at"],
                "ts": grant["issued_at"],
            }
            os.write(fd, (json.dumps(digest, ensure_ascii=False) + "\n").encode())
            os.fsync(fd)
        finally:
            os.close(fd)

    # ── 校验辅助 ─────────────────────────────────────────────────────

    @staticmethod
    def _validate_canonical_path(raw: str | Path) -> str:
        path = Path(str(raw))
        if not str(raw).strip():
            raise HostGrantError("invalid_path: empty")
        if not path.is_absolute():
            raise HostGrantError("invalid_path: must be absolute")
        if ".." in path.parts:
            raise HostGrantError("invalid_path: '..' segments refused")
        if _GRANT_UNSAFE_PATH_CHARS.search(str(raw)):
            raise HostGrantError("invalid_path: glob/wildcard refused")
        return str(os.path.realpath(path))

    def _read_grant(self, grant_id: str) -> dict:
        if not _GRANT_ID_RE.fullmatch(grant_id or ""):
            raise HostGrantError("invalid_grant: bad grant id")
        path = self._grants_dir / f"{grant_id}.json"
        if path.is_symlink() or not path.is_file():
            raise HostGrantError(f"invalid_grant: {grant_id} missing")
        fd = self._open_private(path, os.O_RDONLY)
        try:
            with os.fdopen(fd, "r", encoding="utf-8") as stream:
                # consume/revoke rewrite this inode under LOCK_EX. Readers must
                # join that lock domain before observing its JSON snapshot.
                fcntl.flock(stream.fileno(), fcntl.LOCK_SH)
                data = json.loads(stream.read())
        except (OSError, ValueError) as exc:
            raise HostGrantError("invalid_grant: unreadable") from exc
        if data.get("schema") != GRANT_SCHEMA:
            raise HostGrantError("invalid_grant: schema mismatch")
        return data

    def _scope_decision(
        self,
        grant: dict,
        *,
        tool_name: str,
        canonical_path: str | Path,
        operation: str,
        requester_session_id: str,
    ) -> tuple[bool, str]:
        try:
            resolved = self._validate_canonical_path(canonical_path)
        except HostGrantError as exc:
            return False, f"grant_scope_mismatch: {exc}"
        if grant.get("status") == "revoked":
            return False, "grant_revoked"
        if grant.get("status") == "consumed":
            return False, "grant_consumed"
        if grant.get("tool_name") != tool_name:
            return False, "grant_scope_mismatch: tool"
        if grant.get("operation") != operation:
            return False, "grant_scope_mismatch: operation"
        if grant.get("requester_session_id") != requester_session_id:
            return False, "grant_scope_mismatch: session"
        if grant.get("canonical_path") != resolved:
            # 授权目标可能已被替换（symlink/改名/重定向）——一律按 scope
            # 失配拒绝，不跟随新目标逃逸（§6.3-3/4）。
            return False, "grant_scope_mismatch: canonical path escaped"
        expires = _parse_ts(str(grant.get("expires_at") or ""))
        if expires is None or expires <= system_local_now():
            return False, "grant_expired"
        return True, ""

    # ── 公开 API ──────────────────────────────────────────────────────

    def issue(
        self,
        *,
        tool_name: str,
        canonical_path: str | Path,
        operation: str,
        requester_session_id: str,
        max_uses: int = 1,
        ttl_s: int,
        approver_identity: str = "authenticated-local-user",
        grant_id: str | None = None,
        request_binding: Mapping[str, Any] | None = None,
    ) -> dict:
        if operation not in _GRANT_OPERATIONS:
            raise HostGrantError("invalid_grant: unknown operation")
        if max_uses < 1:
            raise HostGrantError("invalid_grant: max_uses must be >= 1")
        if ttl_s <= 0:
            raise HostGrantError("invalid_grant: ttl must be positive")
        resolved = self._validate_canonical_path(canonical_path)
        with self._proc_lock:
            self._ensure_layout()
            if not self._audit_chain_intact():
                raise HostGrantError(
                    "audit_chain_broken: refusing to issue new grants"
                )
            gid = grant_id or secrets.token_hex(12)
            if not _GRANT_ID_RE.fullmatch(gid):
                raise HostGrantError("invalid_grant: bad grant id")
            grant_path = self._grants_dir / f"{gid}.json"
            if grant_path.is_symlink() or grant_path.exists():
                raise HostGrantError(
                    "grant_store_insecure: grant file exists or is a symlink"
                )
            now = system_local_now()
            binding = dict(request_binding) if request_binding else {}
            policy_hash = ""
            if binding:
                policy_hash = hashlib.sha256(
                    json.dumps(binding, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":")).encode()
                ).hexdigest()
            grant = {
                "schema": GRANT_SCHEMA,
                "grant_id": gid,
                "requester_session_id": requester_session_id,
                "agent_id": "",
                "tool_name": tool_name,
                "resource_type": "filesystem",
                "canonical_path": resolved,
                "operation": operation,
                "recursive": False,
                "max_uses": max_uses,
                "uses": 0,
                "version": 1,
                "expires_at": (now + timedelta(seconds=ttl_s)).isoformat(),
                "policy_hash": policy_hash,
                "request_binding": binding,
                "approver_identity": approver_identity,
                "status": "approved",
                "issued_at": now.isoformat(),
            }
            # P0-1 防线 A：签发即 MAC（进程内密钥）；此后任何字段改动都会
            # 使消费/撤销侧验签失败。
            grant["key_id"] = _GRANT_KEY_ID
            grant["mac"] = _grant_record_mac(grant)
            self._write_grant_atomic(grant_path, grant)
            self._append_audit("issue", grant)
            self._append_index(grant)
            return dict(grant)

    def _write_grant_atomic(self, path: Path, grant: dict) -> None:
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(grant, ensure_ascii=False, sort_keys=True))
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise HostGrantError("store_io_failed") from exc
        os.replace(tmp, path)
        dir_fd = os.open(self._grants_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)

    def peek(self, grant_id: str) -> dict:
        """只读快照（不消费、不改状态）：消费方先取 canonical_path/绑定字段再消费.

        与 check/consume 的区别：peek 不做 scope 校验（调用方随后必须以
        check/consume 全维度校验），仅保证 grant 文件可读且 schema 匹配。
        P0-1：验签失败的记录以只读快照返回并附 ``_sig_unverified=True``
        标记（无密钥者伪造/篡改/他进程签发/服务重启旧记录），消费方
        （execute_command）必须拒绝此类记录。
        """
        out = dict(self._read_grant(grant_id))
        if not _grant_sig_ok(out):
            out["_sig_unverified"] = True
        return out

    def check(
        self,
        grant_id: str,
        *,
        tool_name: str,
        canonical_path: str | Path,
        operation: str,
        requester_session_id: str,
    ) -> tuple[bool, str]:
        """只读判定（不消费）。grant 文件安全态不满足即 grant_store_insecure。"""
        try:
            grant = self._read_grant(grant_id)
        except HostGrantError as exc:
            if "grant_store_insecure" in str(exc):
                return False, str(exc)
            raise
        if not _grant_sig_ok(grant):
            # P0-1：伪造/篡改/他进程签发/服务重启旧记录——一律拒绝。
            return False, "grant_signature_invalid"
        ok, reason = self._scope_decision(
            grant, tool_name=tool_name, canonical_path=canonical_path,
            operation=operation, requester_session_id=requester_session_id,
        )
        if not ok and "expired" in reason:
            # 审查 P2-4：审计追加必须与消费侧同锁，防止并发 append 交错破坏
            # 哈希链（链断会停签发——伤及无关 issuance）。
            with self._proc_lock:
                self._append_audit_safe("expire", grant, reason)
        return ok, reason

    def consume(
        self,
        grant_id: str,
        *,
        tool_name: str,
        canonical_path: str | Path,
        operation: str,
        requester_session_id: str,
    ) -> dict | None:
        """消费一次使用额度（flock + version CAS）；并发只允许一个赢家。"""
        with self._proc_lock:
            self._ensure_layout()
            grant = self._read_grant(grant_id)
            if not _grant_sig_ok(grant):
                # P0-1：伪造/篡改/他进程签发/服务重启旧记录——拒绝消费。
                self._append_audit_safe("deny", grant, "grant_signature_invalid")
                return None
            ok, reason = self._scope_decision(
                grant, tool_name=tool_name, canonical_path=canonical_path,
                operation=operation, requester_session_id=requester_session_id,
            )
            if not ok:
                event = "deny" if "consumed" in reason else "error"
                self._append_audit_safe(event, grant, reason)
                return None
            path = self._grants_dir / f"{grant_id}.json"
            fd = self._open_private(path, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                with os.fdopen(os.dup(fd), "r", encoding="utf-8") as back:
                    fresh = json.loads(back.read())
                if not _grant_sig_ok(fresh):
                    # P0-1：锁内窗口被替换为不可信内容（含他进程签名或
                    # 无密钥伪造）——拒绝，绝不把不可信内容重签洗白。
                    self._append_audit_safe("deny", fresh, "grant_signature_invalid")
                    return None
                if fresh.get("version") != grant["version"]:
                    # CAS 失败：另一消费者已推进版本 → 本方落败。
                    self._append_audit_safe("deny", fresh, "consumed")
                    return None
                fresh["uses"] = int(fresh.get("uses", 0)) + 1
                fresh["version"] = int(fresh["version"]) + 1
                if fresh["uses"] >= int(fresh["max_uses"]):
                    fresh["status"] = "consumed"
                # P0-1：状态推进后重签（旧 MAC 随内容失配，防半更新文件）。
                fresh["key_id"] = _GRANT_KEY_ID
                fresh["mac"] = _grant_record_mac(fresh)
                # 同一 flock fd 原地重写：先截断，防止旧内容残留（JSON "Extra data"）。
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                with os.fdopen(os.dup(fd), "w", encoding="utf-8") as writer:
                    writer.write(
                        json.dumps(fresh, ensure_ascii=False, sort_keys=True)
                    )
                    writer.flush()
                    os.fsync(writer.fileno())
                self._append_audit_safe("consume", fresh)
                return dict(fresh)
            finally:
                os.close(fd)

    def revoke(self, grant_id: str, *, revoked_by: str) -> None:
        """撤销授权；与 consume 同一 flock+version 语义（审查 b7691f4e P1-2）。

        在 grant 文件**同一 inode** 上 flock → 重读 fresh → 置 revoked 并递增
        version → 原地重写。任何在 revoke 之前完成首读的并发 consume，其
        version CAS 必然失败（version 已被推进），不会在 stale fd 上"复活"
        已撤销授权；也不再经 tmp+rename 换 inode 绕开锁域。
        """
        with self._proc_lock:
            self._ensure_layout()
            self._read_grant(grant_id)  # 安全校验（schema/属主/权限），写入以锁内 fresh 为准
            path = self._grants_dir / f"{grant_id}.json"
            fd = self._open_private(path, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                with os.fdopen(os.dup(fd), "r", encoding="utf-8") as back:
                    fresh = json.loads(back.read())
                if not _grant_sig_ok(fresh):
                    # P0-1：不可信记录拒绝改写——把伪造内容重签成 revoked
                    # 等于洗白（文件从此持有本进程有效签名）。拒绝并审计。
                    self._append_audit_safe("deny", fresh, "grant_signature_invalid")
                    raise HostGrantError(
                        "invalid_grant: signature verification failed (refusing revoke)"
                    )
                fresh["status"] = "revoked"
                fresh["version"] = int(fresh.get("version", 0)) + 1
                # P0-1：状态推进后重签（旧 MAC 随内容失配）。
                fresh["key_id"] = _GRANT_KEY_ID
                fresh["mac"] = _grant_record_mac(fresh)
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                with os.fdopen(os.dup(fd), "w", encoding="utf-8") as writer:
                    writer.write(
                        json.dumps(fresh, ensure_ascii=False, sort_keys=True)
                    )
                    writer.flush()
                    os.fsync(writer.fileno())
                self._append_audit("revoke", fresh, revoked_by)
            finally:
                os.close(fd)


def _realpath_str(p: str | Path) -> str:
    return os.path.realpath(os.path.expanduser(str(p)))


def _paths_overlap(a: str, b: str) -> bool:
    """a 与 b 任一方是另一方祖先（含相等）即重叠（P0-1 fail-closed 判定）。"""
    if a == b:
        return True
    sep = os.sep
    na, nb = a.rstrip(sep) + sep, b.rstrip(sep) + sep
    return a.startswith(nb) or b.startswith(na)


def _grant_home_writable_roots() -> list[str]:
    """沙盒可写根危险集合（防线 B 判定输入）。

    覆盖两类沙盒的真实可写面：
    - bwrap（Deepin/Linux）：--bind workdir workdir（工作区/代码根）、
      LFL_DATA_DIR（生产曾位于 workspace 内——本 P0 的根源）、/tmp；
    - sandbox-exec（macOS）：工作区、/tmp(/private/tmp)、~/.cache、
      ~/Library/Caches、~/.npm、EXEC_SANDBOX_MACOS_WRITABLE 追加项
      （与 sandbox.py macos_writable_roots 保持同一危险集合）。
    """
    candidates = [
        str(Path(__file__).resolve().parents[3]),  # 工作区/代码根
    ]
    env_data = os.environ.get("LFL_DATA_DIR", "").strip()
    if env_data:
        candidates.append(env_data)
    for part in os.environ.get("EXEC_SANDBOX_MACOS_WRITABLE", "").split(os.pathsep):
        if part.strip():
            candidates.append(part.strip())
    home = Path.home()
    candidates += [
        "/tmp",
        "/private/tmp",
        str(home / ".cache"),
        str(home / "Library" / "Caches"),
        str(home / ".npm"),
    ]
    return candidates


def ensure_grant_home_isolated(home: str | Path) -> Path:
    """P0-1 防线 B：grant home 必须位于所有沙盒可写根之外（fail-closed）。

    校验（任何一步不确定即 raise HostGrantError("grant_store_insecure: …")）：
    1. realpath 解析（消解 symlink 重定向，如 env 指向 workspace 内的链接）；
    2. 与每个可写根**双向**重叠（相等/互为祖先）即拒绝；
    3. 已存在祖先链逐级复核：非 symlink 段、属主为本用户或 root、
       无 group/other 写位（不存在部分由 mkdir(0700) 创建）。
    """
    real = _realpath_str(home)
    for cand in _grant_home_writable_roots():
        rc = _realpath_str(cand)
        if _paths_overlap(real, rc):
            raise HostGrantError(
                f"grant_store_insecure: grant home {real} overlaps "
                f"sandbox-writable root {rc}"
            )
    node = Path(real)
    chain: list[Path] = []
    while True:
        chain.append(node)
        if node == node.parent:
            break
        node = node.parent
    for anc in reversed(chain):  # 从根向叶
        if not anc.exists():
            continue
        try:
            info = anc.lstat()
        except OSError as exc:
            raise HostGrantError(
                f"grant_store_insecure: lstat failed on {anc}"
            ) from exc
        if stat.S_ISLNK(info.st_mode):
            # realpath 已消解；此时尚见 symlink 段说明存在竞态窗口——拒绝。
            raise HostGrantError(f"grant_store_insecure: symlink segment {anc}")
        if info.st_uid not in (os.getuid(), 0):
            raise HostGrantError(
                f"grant_store_insecure: owner {info.st_uid} on {anc}"
            )
        if stat.S_IMODE(info.st_mode) & 0o022:
            raise HostGrantError(
                f"grant_store_insecure: group/other-writable {anc}"
            )
    return Path(real)


def grant_home_guard_candidates() -> list[str]:
    """workdir 禁区判定候选（execute_command 侧）：生效 home + 平台默认 home。

    env 指向不安全位置时该 env 被整体 fail-closed（授权通道拒绝），但默认
    home 仍是真实账本候选，继续作为禁区参与判定。
    """
    out: list[str] = []
    env = os.environ.get("LFL_HOST_GRANT_HOME", "").strip()
    if env:
        with contextlib.suppress(HostGrantError):
            out.append(
                _realpath_str(ensure_grant_home_isolated(Path(env).expanduser()))
            )
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "state")
    out.append(_realpath_str(base / "lfl-host-grants"))
    seen: set[str] = set()
    uniq: list[str] = []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def host_grant_store_home() -> Path:
    """host-grant 账本 home 唯一推导（P0-1 防线 B：独立安全状态目录）.

    推导顺序：LFL_HOST_GRANT_HOME（显式部署/测试覆盖）>
    $XDG_STATE_HOME/lfl-host-grants > ~/.local/state/lfl-host-grants。
    返回**基准目录**；grants 子目录由 HostCapabilityGrantStore.__init__
    统一追加一次（类契约 ``<home>/grants``）。

    P0-1（2026-11-14，独立 Reviewer P0）：此前基准取 LFL_DATA_DIR env >
    代码根/data——生产 LFL_DATA_DIR 位于 workspace 内，bwrap --bind
    workdir 下模型可改写 grants/audit，伪造 approved 记录即获无审批的
    宿主文件 bind。现改为与普通数据目录**分离**的稳定状态目录，并经
    ensure_grant_home_isolated() fail-closed 校验（重叠/symlink/属主/
    权限）。旧不可信 grants 不自动迁移；web 审批与工具消费同源调用本
    函数（web/routes.py、tools/builtin/execute_command.py）。
    """
    env = os.environ.get("LFL_HOST_GRANT_HOME", "").strip()
    if env:
        home = Path(env).expanduser()
    else:
        xdg = os.environ.get("XDG_STATE_HOME", "").strip()
        base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "state")
        home = base / "lfl-host-grants"
    return ensure_grant_home_isolated(home)


def _host_grant_resume_active(rec: dict) -> bool:
    """Observe the existing signed grant; never consume or renew it."""
    request = rec.get("host_request") or {}
    gid = str(rec.get("host_grant_id") or "")
    if not gid or not isinstance(request, dict):
        return False
    try:
        store = HostCapabilityGrantStore(host_grant_store_home())
        grant = store.peek(gid)
        binding = grant.get("request_binding") or {}
        expected = {
            "request_id": rec.get("id"),
            "command_sha256": request.get("host_command_sha256"),
            "cwd": request.get("host_cwd"),
            "file_sha256": request.get("host_file_sha256"),
        }
        if (grant.get("_sig_unverified") or grant.get("status") != "approved"
                or not all(expected.values()) or binding != expected
                or request.get("host_session_id") != rec.get("session_id")
                or int(grant.get("uses", 0)) >= int(grant.get("max_uses", 0))):
            return False
        # Same scope/expiry predicate as check/consume, on the signed snapshot.
        # No audit writes on a polling read. Execution still rechecks everything.
        ok, _ = store._scope_decision(
            grant, tool_name=str(rec.get("tool_name") or ""),
            canonical_path=str(request.get("host_canonical_path") or ""),
            operation=str(request.get("host_operation") or ""),
            requester_session_id=str(rec.get("session_id") or ""),
        )
        return ok
    except (HostGrantError, OSError, ValueError, TypeError, OverflowError):
        return False


def _verify_receipt_resume_active(rec: dict, audit_dir: str | Path | None) -> bool:
    """Observe the exact issued receipt, using the existing merge validity check."""
    from llm_loop.introspection.merge_queue import check_verify_covers_base, load_receipts

    request = rec.get("host_request") or {}
    ref = str(rec.get("verify_receipt_id") or "")
    if not audit_dir or not ref or not isinstance(request, dict):
        return False
    if not all(request.get(k) for k in ("host_lane_id", "host_base_sha", "host_head_sha", "host_review_sha256", "host_reviewer_model")):
        return False
    receipts = load_receipts(Path(audit_dir) / "verify_receipts.jsonl")
    row = receipts.get(ref) or {}
    evidence = str(row.get("evidence") or "")
    suffix = f":{request['host_review_sha256']}:request:{rec.get('id')}:approver:{rec.get('decided_by')}"
    if (not evidence.startswith(("host-review:", "host-code-review-reuse:", "host-local-validation:"))
            or not evidence.endswith(suffix)
            or row.get("reviewer") != request.get("host_reviewer_model")
            or str(row.get("scope") or "") != str(request.get("host_scope") or "")):
        return False
    entry = {"verify_ref": ref, "lane_id": request["host_lane_id"],
             "base_main_sha": request["host_base_sha"], "head_sha": request["host_head_sha"]}
    return check_verify_covers_base(entry, receipts).get("verdict") == "pass"


def approval_resume_active(rec: dict, *, now_epoch: float | None = None,
                           audit_dir: str | Path | None = None) -> bool:
    """One wake-hint validity predicate; each approval kind retains its own authority."""
    if not rec or rec.get("_sig_unverified"):
        return False
    wait = rec.get("managed_wait") or {}
    if (not all(wait.get(k) for k in ("goal_id", "generation", "workspace"))
            or rec.get("origin_goal_id") != wait.get("goal_id")
            or rec.get("origin_goal_generation") != wait.get("generation")
            or rec.get("origin_workspace") != wait.get("workspace")):
        return False
    if rec.get("status") != "approved" or rec.get("consumed_at"):
        return False
    kind = rec.get("request_kind", "command")
    if kind == "host_grant":
        return _host_grant_resume_active(rec)
    if kind in ("verify_receipt", WITNESS_KIND):
        # 见证卡批准后同样经 Host 签发 verify_ref：凭据有效性判据与 verify_receipt 同源。
        # 只有携带受管等待绑定（managed_wait）的见证卡能走到这里——绑定由
        # originate_witnessed_verify 从来源卡逐项核对后继承。
        return _verify_receipt_resume_active(rec, audit_dir)
    if kind != "command":
        return False
    expires = _parse_ts(str(rec.get("token_expires_at") or ""))
    now = time.time() if now_epoch is None else now_epoch
    return expires is not None and expires.timestamp() > now


def verify_receipt_served_fact(request_id: str, *, audit_dir: str, repo_root: str) -> dict:
    """审批接续通知「已生效」的机械事实判定（Owner 2026-12-12 03:08 P0，TASK-e45cd68b-008）。

    只认真实执行事实链，任一环不可核验即 held/unreadable（不猜测、不把「读不到」当
    「已失效」）：

    request_id → escalation_requests 记录（kind=verify_receipt、approved、签名可核、
    host_request 字段完整）→ verify_receipts 账本行（scope=merge/local_merge、
    result=pass、evidence 后缀精确匹配该 request 与 approver、reviewer/scope 一致）
    → lane head 已可达 main（``git merge-base --is-ancestor``，物理合并完成的机械证明）。

    与 ``approval_resume_active`` 的分工：后者判定「唤醒提示是否仍是活凭据」（含
    consumed_at/TTL/Goal 归属，任一变化即拒绝领取）；本方法判定「底数工作是否已被真实
    执行并合并」——回执在此是**执行证据**而非活凭据，故不做 TTL/消费态检查（TTL 过期
    不改变「已合并」事实），但 approved/签名/回执匹配任一不成立即不判 served。
    未合并（head 不可达 main）→ held：唤醒提示仍有效，保持 queued 交给既有领取闸。

    返回 {"verdict": "served"|"held"|"unreadable", "reason": str, "receipt_id": str,
          "evidence": str, "head_sha": str}。
    """
    out = {"verdict": "held", "reason": "", "receipt_id": "", "evidence": "", "head_sha": ""}
    rid = str(request_id or "")
    if not rid or not audit_dir or not repo_root:
        out["reason"] = "missing_request_id_or_paths"
        return out
    from pathlib import Path as _Path

    store = EscalationStore(str(_Path(audit_dir) / "escalation_requests.json"))
    try:
        rec = store.get(rid)
    except Exception:  # noqa: BLE001 — 账本损坏/暂不可读按 unreadable（HOLD）处理
        out["verdict"] = "unreadable"
        out["reason"] = "escalation_ledger_unreadable"
        return out
    if rec is None:
        if not (_Path(audit_dir) / "escalation_requests.json").exists():
            out["verdict"] = "unreadable"
            out["reason"] = "escalation_ledger_missing"
            return out
        out["reason"] = "request_unknown"
        return out
    if rec.get("_sig_unverified"):
        out["verdict"] = "unreadable"
        out["reason"] = "signature_unverified"
        return out
    if rec.get("request_kind", "command") != "verify_receipt":
        out["reason"] = "request_kind_not_verify_receipt"
        return out
    if rec.get("status") != "approved":
        out["reason"] = "request_not_approved"
        return out
    request = rec.get("host_request") or {}
    ref = str(rec.get("verify_receipt_id") or "")
    if not ref or not isinstance(request, dict):
        out["reason"] = "request_binding_incomplete"
        return out
    if not all(request.get(k) for k in (
        "host_lane_id", "host_base_sha", "host_head_sha",
        "host_review_sha256",
    )):
        out["reason"] = "host_request_incomplete"
        return out
    from llm_loop.introspection.merge_queue import load_receipts

    try:
        receipts = load_receipts(_Path(audit_dir) / "verify_receipts.jsonl")
    except Exception:  # noqa: BLE001 — 回执账本不可读按 unreadable（HOLD）处理
        out["verdict"] = "unreadable"
        out["reason"] = "receipts_ledger_unreadable"
        return out
    row = receipts.get(ref) or {}
    evidence = str(row.get("evidence") or "")
    suffix = f":{request.get('host_review_sha256') or ''}:request:{rid}:approver:{rec.get('decided_by')}"
    if (not evidence.startswith(("host-review:", "host-code-review-reuse:", "host-local-validation:"))
            or not evidence.endswith(suffix)
            or row.get("reviewer") != request.get("host_reviewer_model")
            or str(row.get("scope") or "") != str(request.get("host_scope") or "")):
        out["reason"] = "receipt_identity_mismatch"
        return out
    if str(row.get("result") or "").strip().lower() != "pass":
        out["reason"] = "receipt_not_pass"
        return out
    if str(row.get("scope") or "") not in ("merge", "local_merge"):
        out["reason"] = "receipt_scope_not_merge"
        return out
    head_sha = str(row.get("head_sha") or request.get("host_head_sha") or "")
    if not head_sha:
        out["reason"] = "receipt_head_missing"
        return out
    if not re.fullmatch(r"[0-9a-fA-F]{40,64}", head_sha):
        out["reason"] = "receipt_head_not_hex"
        return out
    import subprocess as _subprocess

    try:
        proc = _subprocess.run(
            ["git", "-C", str(repo_root), "merge-base", "--is-ancestor", head_sha, "main"],
            capture_output=True, timeout=10, check=False,
        )
    except (OSError, _subprocess.TimeoutExpired):
        out["verdict"] = "unreadable"
        out["reason"] = "git_probe_unavailable"
        return out
    if proc.returncode != 0:
        out["reason"] = "lane_head_not_reachable_from_main"
        return out
    out["verdict"] = "served"
    out["reason"] = "receipt_pass_and_merged"
    out["receipt_id"] = ref
    out["evidence"] = f"receipt:{ref}:head:{head_sha[:12]}:merged_into_main"
    out["head_sha"] = head_sha
    return out


def resume_enqueue_once(store: EscalationStore, queue: Any, rec: dict, *, audit_dir: str) -> str:
    """单一可信审批唤醒 helper（routes 与 recovery tick 共用同一实现）。

    唤醒前置（全部满足才入队，任一不满足返回 held:*）：受管等待登记
    （managed_wait：只能由 owner 会话自身的等待流程经 register_managed_wait
    写入，含 goal_id/generation/workspace 绑定）、令牌未消费且未真实过期、
    跨重启签名可核（_sig_unverified 排除）、登记 Goal 仍 active 且 owner 未
    切换到其他 Goal。入队幂等键 = (session, escalation_resume, request id)
    ——队列 receipt 即持久去重账；唤醒消息不含执行授权，不得自动消费一次性
    令牌、不得重放原命令。
    """
    import json as _json

    from llm_loop.introspection.goal import GoalStore

    rid = str(rec.get("id") or "")
    sid = str(rec.get("session_id") or "")
    rec_full = store.get(rid)
    if rec_full is None or not approval_resume_active(rec_full, audit_dir=audit_dir) or rec_full.get("session_id") != sid:
        return "held:not_managed_or_expired"
    # Store.get retains signed managed_wait fields and projects token expiry.
    wait = rec_full.get("managed_wait") or {}
    goal_id = str(wait.get("goal_id") or "")
    generation = str(wait.get("generation") or "")
    workspace = str(wait.get("workspace") or "")
    if not goal_id or not generation or not workspace:
        return "held:no_managed_binding"
    goals = GoalStore(audit_dir)
    goal = goals.get(goal_id)
    if not goal or goal.get("status") != "active" or goal.get("session_id") != sid:
        return "held:origin_goal_inactive_or_owner_changed"
    if generation and GoalStore.generation_of(goal) != generation:
        return "held:origin_goal_generation_changed"
    held = goals.active_identity(sid)
    if held != (goal_id, generation):
        return "held:owner_switched"
    msg = _json.dumps({"kind":"escalation_resume","request_id":rid,
        "resume":"提权审批已由人工批准；请在原授权范围内接续尚未执行的事项。"
        "本消息不含执行授权：不得自动消费一次性令牌、不得重放原命令。"}, ensure_ascii=False)
    outcome = queue.enqueue_once(sid, msg, origin="escalation_resume", origin_operation_id=rid,
                                 expected_workspace_scope=workspace)
    if outcome.get("conflict"):
        return "held:queue_conflict"
    return "duplicate" if outcome.get("duplicate") else "enqueued"
