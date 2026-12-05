"""组件装配工厂（供 CLI 与测试复用）.

将 Settings + LLMClient + ToolRegistry(基础工具+自省/修正/检索工具) +
MemoryStore + ArchiveStore + SessionStore + ArchitectureStatusProvider +
DeclarationValidator + RecordSearcher 装配为 LoopEngine。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from llm_loop import config as _config
from llm_loop.browser.action import BrowserActionAdapter, BrowserActionReceiptStore
from llm_loop.browser.attestation import AttestationVerdict, BindingPolicy, attest_debug_url
from llm_loop.browser.cdp_action_host import CdpBrowserMutationActuator
from llm_loop.browser.cdp_host import CdpReadOnlyBrowserHost
from llm_loop.browser.channel_binding import BrowserChannelBindingCoordinator
from llm_loop.browser.download_contract import session_download_dir
from llm_loop.browser.page_binding import BrowserPageBindingController
from llm_loop.browser.perception import BrowserPerceptionAdapter, BrowserPerceptionStore
from llm_loop.browser.profile_policy import ack_digest, annotation_for, evaluate_profile_class
from llm_loop.config import Settings
from llm_loop.core.history import converge_history_budget
from llm_loop.core.loop import LoopEngine
from llm_loop.core.loop.side_effects import SideEffectRegistry
from llm_loop.core.message import ToolResult
from llm_loop.core.run_context import (
    current_model_label as current_model_label_ctx,
)
from llm_loop.core.run_context import (
    current_session_id,
    workspace_base,
)
from llm_loop.core.run_context import (
    current_session_id as current_session_id_ctx,
)
from llm_loop.core.run_context import (
    workspace_base as runtime_workspace_base,
)
from llm_loop.core.schedule_delivery import ScheduleWakeDelivery
from llm_loop.core.scheduler import (
    ScheduleStore,  # 2026-08-27 BUGFIX: 共享实例装配
    register_event_predicate,
)
from llm_loop.core.session import SessionStore, _validate_session_id
from llm_loop.desktop.backend_macos import backend_for_platform
from llm_loop.desktop.privacy import split_bundle_config
from llm_loop.feedback.honesty import delete_feedback_for_session
from llm_loop.feedback.validator import DeclarationValidator
from llm_loop.fleet.coordinator import ProjectCoordinator  # fleet slice 4 (G1) 生产接线
from llm_loop.introspection.corrections import CorrectionContext, CorrectionToolRegistry
from llm_loop.introspection.docs_search import DocsSearcher
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.host_verify_issuer import (
    HostVerifyAuthority,
    MergeReviewStartTool,
    VerifyReceiptRequestTool,
)
from llm_loop.introspection.search import RecordSearcher

# GOAL-20261015-ac085ab1：settlement 打点/投影装配名顶层化——原 build_engine
# 函数内 import 使 local_imports 棘轮 63→64（豁免仅 optional/plugin，此处两类
# 语义皆不是）；settlement→use_ledger→timekeeping 无回边，顶层化不构成环。
from llm_loop.introspection.settlement import (
    KNOWLEDGE_READ_EVENT_TYPE,
    RuleFeedbackProjection,
    SettlementChannel,
)
from llm_loop.introspection.status import ArchitectureStatusProvider
from llm_loop.introspection.task_evidence import TaskEvidenceVerifier
from llm_loop.llm.client import LLMClient
from llm_loop.llm.model_roles import reviewer_models_configured
from llm_loop.llm.output_budget import (
    SOURCE_CLIENT_EXPLICIT,
    SOURCE_GLOBAL_DEFAULT,
    SOURCE_GLOBAL_EXPLICIT,
)
from llm_loop.llm.providers import dial_target_observation, public_url
from llm_loop.memory.archive import ArchiveStore
from llm_loop.memory.attachments import AttachmentStore
from llm_loop.memory.embedder import HashEmbedder
from llm_loop.memory.episode import EpisodeStore
from llm_loop.memory.evidence import EvidenceError
from llm_loop.memory.multiquery_shadow import MultiqueryShadowProbe, make_llm_rewriter

# 2026-10-21 修复：SemanticRetriever 顶层化——批次2（D7）在 embedder 为空分支
# 新增第二处函数内 import 使 local_imports 棘轮 63→64（豁免仅 optional/plugin，
# 非两类语义）；retriever 只依赖 memory.embedder/retrieve，无回边不构成环。
from llm_loop.memory.retriever import SemanticRetriever
from llm_loop.memory.store import MemoryStore
from llm_loop.memory.synopsis import (
    MAX_SOURCE_SNAPSHOT_CHARS,
    SourceSnapshot,
    SynopsisError,
    SynopsisStore,
)
from llm_loop.methods.learning_journal import LearningJournal
from llm_loop.methods.learning_plane import LearningPlane
from llm_loop.methods.store import (
    MethodStore,  # Method Learning v1：方法卡存储（顶层装配供 corrections/检索共享）
)
from llm_loop.resources.foreground import ForegroundActivityProbe
from llm_loop.resources.governor import ResourceGovernor
from llm_loop.resources.learning_foreground import LearningForegroundActivityProbe
from llm_loop.resources.ledger_projection import ProviderSettlementProjectionIndex
from llm_loop.resources.lfrt_runtime import LFRTAdmissionRuntimeAdapter, make_lfrt_status_fn
from llm_loop.resources.local_runtime import LocalRuntimeConcurrencyAdapter
from llm_loop.resources.provider_calls import ProviderCallCoordinator
from llm_loop.resources.provider_settlement import ProviderCallSettlementJournal
from llm_loop.resources.transport_observation import ShadowTransportRecorder
from llm_loop.runtime.admission_barrier import task_admission_barrier
from llm_loop.runtime.causal_diagnose import diagnose_event_store
from llm_loop.runtime.causality import build_runtime_causal_snapshot
from llm_loop.runtime.knowledge_health import inspect_knowledge_health
from llm_loop.runtime.paths import RuntimePaths, resolve_runtime_paths
from llm_loop.runtime.route_context import get_route_context, set_route_audit_fn

# EVO-20260924-8266b693 B: 顶层导入（runtime/service_control 顶层纯标准库，
# 无循环依赖）——函数内 import 会撞 local_imports 棘轮（factory 63 基线）。
from llm_loop.runtime.service_control import (
    ManagedServiceDeploymentStore,
    ManagedServiceMutationGuard,
    scan_publish_closeout_pending,
    scan_unacknowledged_failed_actions,
)
from llm_loop.runtime.tool_octet import register_octet_sink
from llm_loop.subagent.runner import SubAgentRunner
from llm_loop.timekeeping import system_local_now, system_local_now_iso
from llm_loop.tools import task_runtime as _task_runtime
from llm_loop.tools.builtin.agent_followup import AgentFollowupTool
from llm_loop.tools.builtin.agent_message import AgentMessageTool
from llm_loop.tools.builtin.browser_perceive import BrowserPerceiveTool
from llm_loop.tools.builtin.browser_semantic_execute import BrowserSemanticExecuteTool
from llm_loop.tools.builtin.browser_semantic_operation import (
    BrowserSemanticOperationReceiptStore,
    BrowserSemanticOperationTool,
)
from llm_loop.tools.builtin.cdp_probe import CdpProbeTool
from llm_loop.tools.builtin.desktop_operate import DesktopOperateTool
from llm_loop.tools.builtin.desktop_perceive import DesktopPerceiveTool, make_jsonl_audit_sink
from llm_loop.tools.builtin.dsh_session_read import DshSessionReadTool
from llm_loop.tools.builtin.dsh_task import DshTaskTool
from llm_loop.tools.builtin.edit_file import EditFileTool
from llm_loop.tools.builtin.escalation import EscalationRequestTool, EscalationWaitTool
from llm_loop.tools.builtin.execute_command import ExecuteCommandTool
from llm_loop.tools.builtin.host_access import HostAccessRequestTool
from llm_loop.tools.builtin.inspect_code import InspectCodeTool
from llm_loop.tools.builtin.job_kill import JobKillTool
from llm_loop.tools.builtin.job_output import JobOutputTool
from llm_loop.tools.builtin.job_registry import JobRegistry
from llm_loop.tools.builtin.present_files import PresentFilesTool
from llm_loop.tools.builtin.read_attachment import ReadAttachmentTool
from llm_loop.tools.builtin.read_file import ReadFileTool
from llm_loop.tools.builtin.read_image import ReadImageTool
from llm_loop.tools.builtin.schedule import (
    ScheduleCancelTool,
    ScheduleTool,
    ScheduleUpgradeTool,
)
from llm_loop.tools.builtin.search_files import SearchFilesTool
from llm_loop.tools.builtin.service_control import ServiceControlTool
from llm_loop.tools.builtin.smx_perceive import SmxPerceiveTool
from llm_loop.tools.builtin.source_synopsis import SourceSynopsisTool
from llm_loop.tools.builtin.spawn_subagent import SpawnSubAgentTool
from llm_loop.tools.builtin.subagent_lease import SubAgentLeaseTool
from llm_loop.tools.builtin.subagent_result import SubAgentResultTool
from llm_loop.tools.builtin.subagent_topology import SubagentTopologyTool
from llm_loop.tools.builtin.task_git_commit import TaskGitCommitTool
from llm_loop.tools.builtin.task_state import TaskStateTool
from llm_loop.tools.builtin.verify_path_scope import VerifyPathScopeTool
from llm_loop.tools.builtin.video_generation import VideoGenerationTool
from llm_loop.tools.builtin.wait import WaitTool
from llm_loop.tools.builtin.web_fetch import WebFetchTool
from llm_loop.tools.builtin.web_search import WebSearchTool
from llm_loop.tools.builtin.workflow import WorkflowRunTool
from llm_loop.tools.builtin.workspace_recovery_status import WorkspaceRecoveryStatusTool
from llm_loop.tools.escalation import EscalationStore
from llm_loop.tools.registry import ToolRegistry
from llm_loop.tools.review_gate import make_review_gate_probe
from llm_loop.tools.review_host_admission import HostReviewAdmission, ReviewAdmissionTool
from llm_loop.workspace.artifacts import WorkspaceArtifactStore
from llm_loop.workspace.file_effect_query import FileEffectQueryService
from llm_loop.workspace.file_service import FileService
from llm_loop.workspace.human_file_ops import HumanFileOperationService

# EVO-20260814 P1-A: RUN_MODE 运行模式（对齐 Harness 四种运行模式）
# standard: 全工具集（默认零回归）; ptc: 命令执行为主路径（web 外围降级）;
# minimal: 精简工具集（只读+必要执行）; creative: 宽松默认参数（超时/输出/检索放大）
_RUN_MODE_HIDDEN_TOOLS: dict[str, set[str]] = {
    # minimal: 外围/重工具禁用（web 检索、飞书出站、playwright、record_skill 等）
    "minimal": {
        "web_fetch",
        "web_search",
        "send_feishu_message",
        "create_feishu_doc",
        "send_feishu_attachment",
        "playwright_test",
        "playwright_exec",
        "record_skill",
    },
    # ptc: 命令执行主路径——web 检索类降级（LLM 少走低效 web 往返）；
    # playwright 隐藏（EVO-20260816-96215428 阶段一门控：浏览器执行类工具仅 standard/creative 可见，
    # 对齐 Hermes"仅 terminal 权限会话注册 browser_exec"的注册层门控精神，为单 exec 演进扫清安全前提）
    "ptc": {"web_fetch", "web_search", "playwright_test", "playwright_exec"},
    # creative/standard: 全工具集
    "creative": set(),
    "standard": set(),
}


def _run_mode_hidden(run_mode: str) -> set[str]:
    return _RUN_MODE_HIDDEN_TOOLS.get(run_mode, set())


def job_terminal_predicate(job_id: str) -> bool:
    """job_terminal 事件谓词（只读 snapshot，无副作用；Phase3 M4）.

    终态词表=事实源实际值域（job_registry.py 本地：completed/failed/killed；
    external_execution.py durable 另有 orphaned）。终审 P0-2：初版用
    done/error/cancelled/exited/finished 等臆测词，交集仅 killed——
    正常完成的事件唤醒在生产永不触发。
    """
    from llm_loop.tools.builtin.job_registry import JobRegistry

    snap = JobRegistry.instance().snapshot(str(job_id)) or {}
    return str(snap.get("state", "")).lower() in {"completed", "failed", "killed", "orphaned"}


def review_terminal_predicate(child_id: str, *, _authority: Any = None) -> bool:
    """review_terminal 事件谓词（EVO-20261108-13d53b9c，人工批准 2026-11-08）.

    审查 child 进入 settled（PASS/REVISE/失败终态）即满足——把 job_terminal
    的"完成即唤醒"平移到 review_admission 异步审查，消除父会话等待期的
    墙钟轮询空转（2026-11-08 实测：50 分钟漏查 status、25 连续 wait 零
    status 两次事故）。未知 child / 未装配 authority 一律 False
    （fail-safe 回退超时分支，不误唤醒）。``_authority`` 仅供测试注入。
    """
    authority = _authority if _authority is not None else HostReviewAdmission.current()
    if authority is None:
        return False
    return authority.snapshot_child_state(child_id) == "settled"


def _configure_review_admission(registry: Any, event_store: Any, settings: Settings) -> HostReviewAdmission:
    """Attach the existing Host authority without expanding the factory body."""
    authority = HostReviewAdmission(
        reviewer_models_raw=reviewer_models_configured(
            settings.model_roles_raw, settings.reviewer_models_raw
        )
    )
    authority.attach_event_store(event_store)
    registry.set_review_admission(authority)
    HostReviewAdmission.set_authority(authority)
    return authority


def action_settled_predicate(action_id: str, *, data_dir: str | Path) -> bool:
    """Read the exact managed action's terminal fact; never approve or mutate it."""
    try:
        action = ManagedServiceDeploymentStore(data_dir).read_action(action_id)
    except (OSError, ValueError, TypeError, KeyError):
        return False
    return (
        action is not None
        and action.action_id == action_id
        and action.status in {"succeeded", "failed"}
    )


def _register_runtime_event_predicates(data_dir: str | Path) -> None:
    """Register read-only completion facts in this runtime's data directory."""
    register_event_predicate("job_terminal", job_terminal_predicate)
    register_event_predicate("review_terminal", review_terminal_predicate)
    register_event_predicate(
        "action_settled", lambda ref: action_settled_predicate(ref, data_dir=data_dir),
    )


logger = logging.getLogger(__name__)


def _make_tool_fault_observer(
    status_provider: ArchitectureStatusProvider,
) -> Callable[[str, Any], None]:
    """Bind the existing post-result fault recorder to this engine status provider."""
    def _observer(tool_name: str, result: Any) -> None:
        status = getattr(result, "status", None)
        content = str(getattr(result, "content", "") or "")
        if getattr(status, "value", status) == "success":
            if tool_name == "execute_command" and content.rstrip().endswith(
                "（命令执行成功，无输出）"
            ):
                status_provider.record_tool_fault(
                    tool_name, "empty_output", "exit=0 且 stdout/stderr 均空（哨兵回执形态）"
                )
            return
        first_line = content.splitlines()[0][:200] if content else "(no content)"
        dur = getattr(result, "duration_ms", None)
        detail = f"{first_line} | dur={dur:.0f}ms" if isinstance(dur, (int, float)) else first_line
        # EVO-20261014-459a8a1e: 分层诊断码（E1..E6）随拒绝落 exception_log，
        # 拒绝可按层/按会话统计（edit_file 路径码在 error_detail 前缀）。
        # 严格形态 E<1-6>_<UPPER>，避免任意 E 开头字符串被误统计。
        fence_code = str(getattr(result, "error_type", "") or "")
        if not re.fullmatch(r"E[1-6]_[A-Z_]+", fence_code):
            error_detail = str(getattr(result, "error_detail", "") or "")
            m = re.match(r"\[(E[1-6]_[A-Z_]+)\]", error_detail)
            fence_code = m.group(1) if m else ""
        status_provider.record_tool_fault(
            tool_name, str(getattr(status, "value", status)), detail, fence_code=fence_code
        )
    return _observer


class _CorrectionAdapterTool:
    """把修正/检索工具包装为 Tool 协议（注册进 ToolRegistry，LLM 可见可调）."""

    def __init__(
        self,
        corrections: CorrectionToolRegistry,
        name: str,
        description: str,
        parameters: dict,
        compact_description: str | None = None,
    ) -> None:
        self.name = name
        self.description = description
        self.parameters = parameters
        self.compact_description = compact_description
        self._corrections = corrections

    def execute(self, **kwargs: Any) -> ToolResult:
        return self._corrections.execute(self.name, kwargs)


def _scan_degraded_wake_notify(data_dir: str | Path) -> list[dict[str, Any]]:
    """EVO-20260920-213965a1 案2: 扫 scheduler interop pending 中的 wake 降级通知.

    只挑带 wake_degraded_reason 的条目（普通提醒走既有回显消费路径），
    输出 sid/ts/reason/body，fail-open：扫描失败返回 []。
    """
    results: list[dict[str, Any]] = []
    try:
        inbox = Path(data_dir) / "interop" / "lfl_to_dsh" / "pending"
        for path in sorted(
            (p for p in inbox.glob("*-sched-*.json") if p.is_file()),
            key=lambda p: p.name,
            reverse=True,
        )[:20]:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if payload.get("from") != "lfl-scheduler" or payload.get("topic") != "notify":
                continue
            if not payload.get("wake_degraded_reason"):
                continue
            results.append(
                {
                    "sid": payload.get("ref"),
                    "ts": payload.get("ts"),
                    "reason": payload.get("wake_degraded_reason"),
                    "body": str(payload.get("body") or "")[:120],
                }
            )
    except Exception:  # noqa: BLE001 — 投影扫描 fail-open
        return []
    return results


_GATE_SCAN_TTL_SECONDS = 24 * 3600  # P2-1：陈旧门状态时间窗（对齐 failed_service_actions 口径）


def _scan_publish_closeout_pending(data_dir: str | Path) -> list[dict[str, Any]]:
    """EVO-20261112-fd945e83: 薄委托单源扫描（runtime/service_control 为权威实现）."""
    try:
        return scan_publish_closeout_pending(data_dir)
    except Exception:  # noqa: BLE001 — 投影 fail-open
        return []


def _scan_pending_compaction_gates(data_dir: str | Path) -> list[dict[str, Any]]:
    """EVO-20261017-53c394bd C1: 扫未闭合的压缩恢复确认门.

    遍历 <data_dir>/compaction_snapshots/*/gate_state.json，挑 pending=True
    或 escalated=True 的会话；输出 session_id/状态/attempt/manifest ref，
    fail-open：扫描失败返回 []。
    P2-1：按 state 文件 mtime 倒序（文件名恒为 gate_state.json，按名排序
    无意义）+ 24h TTL——陈旧门不再计入 pending_actions 投影，防投影提示
    永久累积陈旧项。
    """
    results: list[dict[str, Any]] = []
    try:
        root = Path(data_dir) / "compaction_snapshots"
        now = time.time()
        # P2-3（五轮复审）：逐文件容错——单个坏文件只跳过自身，不使整个扫描
        # fail-open 返回 []；mtime 每文件只 stat 一次，排序期不再触碰文件系统。
        fresh: list[tuple[float, Path]] = []
        for p in root.glob("*/gate_state.json"):
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if p.is_file() and now - mtime <= _GATE_SCAN_TTL_SECONDS:
                fresh.append((mtime, p))
        for _mtime, state_file in sorted(fresh, key=lambda t: t[0], reverse=True)[:20]:
            try:
                payload = json.loads(state_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):  # JSONDecodeError 是 ValueError 子类
                continue
            pending = bool(payload.get("pending"))
            escalated = bool(payload.get("escalated"))
            degraded = bool(payload.get("status") == "degraded")  # P2-2：含降级态
            # 复审修复（R2 P2-1）：abandoned 是 resolved-by-design 终态，
            # 不进 pending 投影（防永久滞留噪音）；审计走事件流+
            # gate_state.json（TTL 到期由既有 terminal 清收路径回收）。
            if not (pending or escalated or degraded):
                continue
            # rev6（EVO-20261112-4f95db8e）：投影增补 mode/escalations_total
            # ——预算耗尽后的门不再重注入，运维需可区分。
            _observe_only = bool(payload.get("observe_only"))
            results.append(
                {
                    "session_id": payload.get("session_id") or state_file.parent.name,
                    "state": (
                        "escalated" if escalated else ("degraded" if degraded else "pending")
                    ),
                    "mode": "observe_only" if _observe_only else "enforce",
                    # 审查修复（P2-1）：legacy gate_state 无该键时归一为 0，
                    # 避免运维投影出现 None 三态。
                    "escalations_total": int(payload.get("escalations_total") or 0),
                    "attempt": payload.get("attempt"),
                    "manifest_ref": payload.get("manifest_sha256"),
                    "manifest_rel_path": payload.get("manifest_rel_path"),
                    "reason": payload.get("reason"),
                    "created_at": payload.get("created_at") or payload.get("degraded_at"),
                }
            )
    except Exception:  # noqa: BLE001 — 投影扫描 fail-open
        return []
    return results


def _archive_gate_removal(
    snapshots_root: Path, rel_path: str, raw: bytes, reason: str, payload: dict | None = None
) -> None:
    """收割/迁移共用的归档审计（窄复审 P2-4）：删除前逐文件落 sha256 记录.

    与 scripts/migrate_compaction_gate_states.py 的行格式一致（同
    _migrated-<date>.jsonl 流，含 content_digest 字段；payload 不可解析时
    置 None），迁移脚本的幂等去重按 sha 扫全量归档文件，因此收割路径
    写入同一归档流即被去重覆盖。

    时钟权威（TASK-8e22c083-002）：stamp/migrated_at 走 host-local
    （llm_loop.timekeeping 契约；timekeeping 守卫禁止新增 UTC 时钟的
    now() 落盘序列化，注释里出现该字面量同样会被扫中）。与迁移脚本
    （UTC，脚本侧存量）在 migrated_at 的 tz 差异不影响 sha256 去重
    与行字段格式。
    """
    stamp = system_local_now().strftime("%Y%m%d")
    digest: str | None = None
    if isinstance(payload, dict):
        digest = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
    row = {
        "migrated_at": system_local_now_iso(),
        "reason_class": reason,
        "original_path": rel_path,
        "content_digest": digest,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "evo": "EVO-20261105-7eb1e99f",
    }
    with (snapshots_root / f"_migrated-{stamp}.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _expire_stale_compaction_gates(data_dir: str | Path) -> dict[str, int]:
    """EVO-20261105-7eb1e99f(b)：TTL 到期的确认门复用 superseded 机制收终态并清理.

    遍历 <data_dir>/compaction_snapshots/*/gate_state.json，对 mtime 超过
    _GATE_SCAN_TTL_SECONDS 的文件：pending/escalated（活确认门）先就地改写为
    superseded 终态（superseded_reason=ttl_expired，复用 rev4 语义）再删除
    ——先落终态后删除是为崩溃窗口自愈：中断残留的终态文件下次扫描直接删除；
    已是终态（superseded/confirmed）的过期文件直接删除（自愈路径）。
    删除前一律先归档（窄复审 P2-4：收割路径与迁移脚本审计对称）。
    manifest（恢复材料，write-once）保留不动；degraded 不动（完整性观察
    非确认门）。不可解析文件：新鲜的计 errors 待观察，过期的归档
    （reason=stale_unparseable）后删除——不再永久重复计数（P2-4）。
    fail-open：单文件失败只跳过自身；返回分类计数供启动日志观测。
    """
    stats = {
        "superseded_expired": 0,
        "terminal_removed": 0,
        "stale_unparseable_removed": 0,
        "kept": 0,
        "errors": 0,
    }
    try:
        root = Path(data_dir) / "compaction_snapshots"
        now = time.time()
        for state_file in root.glob("*/gate_state.json"):
            raw: bytes | None = None
            payload: dict | None = None
            try:
                raw = state_file.read_bytes()
                payload = json.loads(raw.decode("utf-8"))
            except (OSError, ValueError):
                # 读不出/坏 JSON：新鲜的计 errors；过期的归档后清理
                try:
                    stale = now - state_file.stat().st_mtime > _GATE_SCAN_TTL_SECONDS
                except OSError:
                    stats["errors"] += 1
                    continue
                if stale and raw is not None:
                    _archive_gate_removal(
                        root,
                        state_file.relative_to(root.parent).as_posix(),
                        raw,
                        "stale_unparseable",
                    )
                    state_file.unlink(missing_ok=True)
                    stats["stale_unparseable_removed"] += 1
                else:
                    stats["errors"] += 1
                continue
            if not isinstance(payload, dict):
                # JSON 合法但非 dict（窄复审 P2-4）：新鲜计 errors 观察，
                # 过期归档后清理——不再永久重复计数
                try:
                    non_dict_stale = now - state_file.stat().st_mtime > _GATE_SCAN_TTL_SECONDS
                except OSError:
                    stats["errors"] += 1
                    continue
                if non_dict_stale and raw is not None:
                    try:
                        _archive_gate_removal(
                            root,
                            state_file.relative_to(root.parent).as_posix(),
                            raw,
                            "stale_non_dict",
                        )
                    except OSError:
                        stats["errors"] += 1
                        continue
                    state_file.unlink(missing_ok=True)
                    stats["stale_unparseable_removed"] += 1
                else:
                    stats["errors"] += 1
                continue
            mtime_stale = now - state_file.stat().st_mtime > _GATE_SCAN_TTL_SECONDS
            if not mtime_stale or payload.get("status") == "degraded":
                stats["kept"] += 1
                continue
            rel = state_file.relative_to(root.parent).as_posix()
            reason: str | None = None
            if payload.get("pending") or payload.get("escalated"):
                payload["pending"] = False
                payload["superseded"] = True
                # host-local 时钟权威（timekeeping 契约，TASK-8e22c083-002）；
                # 引擎 rev4 路径同字段的 _dt.UTC 拼写为存量债，待后续统一。
                payload["superseded_at"] = system_local_now_iso()
                payload["superseded_reason"] = "ttl_expired"
                tmp = state_file.with_name("gate_state.json.tmp")
                tmp.write_text(
                    json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8"
                )
                os.replace(tmp, state_file)
                # R5 P2-c：归档与 content_digest 同口径——superseded 支路归档
                # 终态字节（os.replace 后重读），sha256/digest/payload 三者一致
                raw = state_file.read_bytes()
                reason = "superseded_expired"
            elif payload.get("superseded") or payload.get("consumed_at"):
                reason = "terminal_removed"
            else:
                stats["kept"] += 1
                continue
            # 归档先行（P1）：归档失败绝不删除——审计优先于空间回收，
            # 文件留待下轮扫描自愈重试（已写终态的走 terminal_removed 支路）。
            if raw is not None:
                try:
                    _archive_gate_removal(root, rel, raw, reason, payload=payload)
                except OSError:
                    stats["errors"] += 1
                    continue
            state_file.unlink(missing_ok=True)
            assert reason is not None
            stats[reason] += 1
    except Exception:  # noqa: BLE001 — 生命周期收割 fail-open
        return stats
    return stats


def _scan_failed_service_actions(data_dir: str | Path) -> list[dict[str, Any]]:
    """EVO-20260920-213965a1 案1 + EVO-20260924-8266b693 B: 扫最近 24h failed 待确认的 restart 动作.

    "待确认"语义（8266b693 B）：failed 且 acknowledged_at 为空；desired 代已前进
    （被新动作接管）不再从投影抹除——标注 superseded=True 保留痕迹，直到
    verify_acknowledge(verdict=accept) 确认。扫描本体在 runtime/service_control
    单源导出（与引擎开场状态提醒共用）；此处薄委托（顶层导入，见文件头）。
    """
    return scan_unacknowledged_failed_actions(data_dir)


def _read_workspace_changed_flag(data_dir: str) -> dict | None:
    """P1-12: 读 guard 写的工作区变更 flag（data/workspace_changed.json）.

    存在且合法 → 返回 {changed_at, changed_files, note, action}; 不存在/损坏 → None。
    fail-open（读失败不影响 architecture_status）。
    """
    import json
    from pathlib import Path

    p = Path(data_dir) / "workspace_changed.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _cwd_in_system_temp(cwd: Path) -> bool:
    """cwd 是否位于系统临时区（/tmp、TMPDIR、pytest tmp_path、mkdtemp 等）.

    EVO-20260923 根治注册表污染：历史 95 条 retired 垃圾（/tmp/lfl-*、
    /var/folders 下的 pytest/hev0/probe 目录）均由"临时 cwd 被自动注册进
    生产注册表"产生。逃逸阀 LFL_ALLOW_TEMP_WORKSPACE=1（显式要求注册）。
    """
    flag = os.environ.get("LFL_ALLOW_TEMP_WORKSPACE", "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return False
    roots: list[Path] = []
    # macOS 每用户临时区（/var/folders）必须显式覆盖：TMPDIR 被外部改写时
    # gettempdir() 不再指向它，pytest/mkdtemp 目录仍落在该树下（历史 95 条
    # 垃圾中多数即来自 /var/folders 下的 pytest-of-* 目录）。
    for cand in (
        tempfile.gettempdir(),
        "/tmp", "/var/tmp", "/private/tmp", "/private/var/tmp",
        "/var/folders", "/private/var/folders",
    ):
        if not cand:
            continue
        try:
            roots.append(Path(cand).resolve())
        except OSError:
            continue
    return any(cwd == root or root in cwd.parents for root in roots)


def _registry_is_production_default(settings: Any) -> bool:
    """settings.data_dir 是否为代码根默认生产目录（未被 DATA_DIR 显式改写）."""
    try:
        # 经 config 模块动态取 _DEFAULT_DATA_DIR（monkeypatch 接缝；按值 from-import
        # 会固化导入时的常量，测试无法重定向生产默认目录）。
        return Path(settings.data_dir).resolve() == Path(_config._DEFAULT_DATA_DIR).resolve()
    except OSError:
        return False


_DEFAULT_WORKSPACE_ROOT_ENV = "LFL_DEFAULT_WORKSPACE_ROOT"


class DefaultWorkspaceRootError(RuntimeError):
    """P1-3: 默认工作区根不可用（env 显式指向不存在/不可建目录）.

    fail-fast 防配置漂移时静默回退代码根或误建任意显式路径。
    """


def _resolve_default_workspace_root() -> Path:
    """P1-3: workspace_root 未显式给定时的默认工作区根解析.

    优先级: LFL_DEFAULT_WORKSPACE_ROOT env > ~/lfl-workspace（缺省）。
    - env 显式设置（非空白）但目录不存在 → DefaultWorkspaceRootError
      （不自动创建显式配置路径——缺省值才允许 mkdir，防手误静默建目录）；
    - env 指向存在目录 / 缺省值 → 幂等 mkdir(parents, 0700) 后使用。
    与 LFL_WORKSPACE_ROOT（代码身份锚，runtime/identity.py enforce 校验）
    语义完全无关：本变量只决定「AI 默认可写工作区根」，绝不参与身份校验。
    """
    raw = os.environ.get(_DEFAULT_WORKSPACE_ROOT_ENV, "").strip()
    if raw:
        root = Path(raw).expanduser().resolve()
        if not root.is_dir():
            raise DefaultWorkspaceRootError(
                f"{_DEFAULT_WORKSPACE_ROOT_ENV}={raw} 指向的目录不存在: {root}；"
                "默认工作区根 fail-fast（显式配置不自动创建，防静默漂移）"
            )
    else:
        root = (Path.home() / "lfl-workspace").resolve()
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise DefaultWorkspaceRootError(f"默认工作区根不可创建/不可访问: {root}: {exc}") from exc
    return root


def _activate_default_workspace(engine: Any, settings: Any, *, workspace_root: str | None = None) -> None:
    """工作区管理（对齐 DSH Workspace）：注册表 + 旧会话迁移 + 引擎挂载当前工作区.

    2026-09-23 学习风暴根因修复：learning 分支提前 return 曾跳过本步——
    learning 引擎的 session 根停留在平铺 data/sessions（owner key "."），
    读取 web 分桶会话全部 SessionIdConflictError（9.3h 240 次
    worker_exception）。两分支共用本函数，杜绝再次分叉。
    P1-3（2026-10-25）默认工作区根迁出代码根：workspace_root 未显式给定时
    默认根 = LFL_DEFAULT_WORKSPACE_ROOT env（缺省 ~/lfl-workspace，
    _resolve_default_workspace_root 解析+幂等 mkdir 0700；env 显式指向
    不存在目录 → fail-fast），不再是启动 cwd——AI 默认可写区与代码根分离。
    显式 workspace_root 参数（installed CLI 绑定/服务显式装配）仍最高优先。
    例外（EVO-20260923 根治，语义保留）：根位于系统临时目录且注册表为生产默认
    data 目录时不自动注册（评测/子代理/一次性调试目录不再进注册表）。
    """
    from llm_loop.workspace.store import WorkspaceMigrationConflictError, WorkspaceStore

    workspace_store = WorkspaceStore(settings.data_dir)
    if workspace_root is not None:
        root = Path(workspace_root).expanduser().resolve()
    else:
        root = _resolve_default_workspace_root()
    if _cwd_in_system_temp(root) and _registry_is_production_default(settings):
        # 根治点：临时根不写入生产注册表。隔离运行（DATA_DIR 显式指向
        # 临时/评测目录）不受影响——那类注册表本身就是一次性的，照常注册。
        logger.info(
            "[workspace] 默认工作区根位于系统临时目录，跳过自动注册: %s", root
        )
        engine.workspace_store = workspace_store
        current_ws = workspace_store.get_current()
        if current_ws is not None:
            engine.set_workspace(current_ws.path, current_ws.id)
        return
    default_ws = workspace_store.register(str(root))  # 幂等注册
    try:
        workspace_store.migrate_legacy_sessions(settings.data_dir, default_ws)
    except WorkspaceMigrationConflictError:
        logger.error(
            "工作区旧会话迁移存在数据冲突，拒绝自动选择任一副本；请人工核对后再启动",
            exc_info=True,
        )
        raise
    except Exception:  # noqa: BLE001 — 非数据冲突的迁移异常仍保留启动兼容
        logger.warning("工作区旧会话迁移失败（fail-open）；未完成文件保留在旧根", exc_info=True)
    # 首次装配（注册表无 current）→ 默认工作区设为 current 并持久化
    if workspace_root is not None or workspace_store.get_current() is None:
        workspace_store.switch(default_ws.id)
    current_ws = workspace_store.get_current() or default_ws
    engine.workspace_store = workspace_store  # 先挂注册表，set_workspace 可精确按path/id分区
    engine.set_workspace(current_ws.path, current_ws.id)


def _render_subject_refs_facts(entry: Any, data_dir: str | Path) -> str:
    """antidrift R1: 排程条目自报 subject_refs 的唤醒时差量事实段.

    仅机械差量（对象终态/generation 前移/动作状态），零结论性措辞；对象不存在/
    解析失败逐条如实标注"现状不可解析"；refs 非法或空 → 空串（不追加段）。
    解析绝不阻塞唤醒投递（调用点 jobs_facts 同款 fail-open）。
    """

    refs = getattr(entry, "subject_refs", None)
    if not isinstance(refs, list) or not refs:
        return ""
    lines: list[str] = []
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        rtype = str(ref.get("type", "") or "")
        rid = str(ref.get("id", "") or "")
        label = f"{rtype}={rid}" if rtype and rid else "ref"
        try:
            if rtype == "job_id":
                # 模块级已导入 JobRegistry/ManagedServiceDeploymentStore（函数内 import 只减不增）
                snap = JobRegistry.instance().snapshot(rid)
                if snap is None:
                    lines.append(f"{label} 现状不可解析（对象不存在）")
                    continue
                state = str(snap.get("state", "") or "")
                finished_at = snap.get("finished_at")
                when = "-"
                if isinstance(finished_at, (int, float)) and finished_at:
                    when = datetime.fromtimestamp(float(finished_at)).isoformat(timespec="seconds")
                lines.append(f"{label} 终态={state}({when})")
            elif rtype == "expected_generation":
                deployment = ManagedServiceDeploymentStore(data_dir).read()
                if deployment is None:
                    lines.append(f"{label} 现状不可解析（部署状态不存在）")
                    continue
                lines.append(f"desired_generation {rid}→{deployment.generation}")
            elif rtype == "action_id":
                action = ManagedServiceDeploymentStore(data_dir).read_action(rid)
                if action is None:
                    lines.append(f"{label} 现状不可解析（对象不存在）")
                    continue
                lines.append(f"{label} 状态={action.status}({action.updated_at})")
            elif rtype == "review_child":
                # P1-2（合并审查 2026-11-08）：review_child 是一等 subject 类型，
                # 差量渲染必须给出真实终态而非"未知引用类型"。
                authority = HostReviewAdmission.current()
                state = authority.snapshot_child_state(rid) if authority is not None else None
                if state is None:
                    lines.append(f"{label} 现状不可解析（对象不存在或未装配）")
                else:
                    lines.append(f"{label} 终态={state}")
            else:
                lines.append(f"{label} 现状不可解析（未知引用类型）")
        except Exception as exc:  # noqa: BLE001 — 逐条解析 fail-open，如实标注
            lines.append(f"{label} 现状不可解析（{type(exc).__name__}）")
    if not lines:
        return ""
    return "[程序投影·排程对象现状（机械事实·非建议）]\n" + "\n".join(lines)


def _register_service_tools(
    register: Callable[[str, Any], None], settings: Settings, review_gate_recorder: Any
) -> None:
    """Register adapters sharing the configured service and media lifecycle stores."""
    register(
        "service_control",
        ServiceControlTool(
            store=ManagedServiceDeploymentStore(settings.data_dir),
            review_gate_recorder=review_gate_recorder,
        ),
    )
    register(
        "video_generation",
        VideoGenerationTool(
            settings.data_dir, model_root=settings.video_model_root, sd_cli=settings.video_sd_cli
        ),
    )


def _browser_download_dir_provider(settings: Settings) -> Callable[[], str]:
    """M2-A B6：会话级下载目录 provider（build_engine 装配 helper）。

    每次解析取当前 session 的 <data_dir>/browser_downloads/<sha256(session)>/
    downloads（receipt-store 同款围栏形状，session id 不落明文）。
    """
    root = str(Path(settings.data_dir) / "browser_downloads")

    def _current_session_download_dir() -> str:
        return session_download_dir(root, current_session_id_ctx.get() or "anonymous")

    return _current_session_download_dir


def _register_desktop_perceive(register_basic: Any, settings: Settings) -> None:
    """M3 desktop_perceive + M4 desktop_operate 注册（DESIGN-20261027 §5.3/§5.4，D0-A′）。

    桌面感知（只读）与窄操作（写）都在进程内 ctypes、零新依赖/零网络。全平台注册；
    非 darwin 后端缺省 → unsupported_platform 确定性回执（import 安全：llm_loop.desktop
    包不在 import 期加载任何 macOS 框架）。截图落盘 <data_dir>/desktop_perceive/vision；
    审计各自走 §6.4 append-only JSONL（<data_dir>/audit/desktop_{perceive,operate}.jsonl）。

    M4 写能力总开关默认关（settings.desktop_operate_enabled=False）：
    注册面可见但真实投递一律 writes_disabled，dry_run/只读不受限（T8）。
    """
    register_basic(
        "desktop_perceive",
        DesktopPerceiveTool(
            backend=backend_for_platform(
                sys.platform,
                capture_dir=Path(settings.data_dir) / "desktop_perceive" / "vision",
            ),
            session_id_getter=lambda: current_session_id_ctx.get() or "",
            audit_sink=make_jsonl_audit_sink(
                Path(settings.data_dir) / "audit" / "desktop_perceive.jsonl"
            ),
            privacy_extra=split_bundle_config(settings.desktop_privacy_extra),
            see_allowlist=split_bundle_config(settings.desktop_see_allowlist),
        ),
    )
    register_basic(
        "desktop_operate",
        DesktopOperateTool(
            backend=backend_for_platform(sys.platform),
            session_id_getter=lambda: current_session_id_ctx.get() or "",
            audit_sink=make_jsonl_audit_sink(
                Path(settings.data_dir) / "audit" / "desktop_operate.jsonl"
            ),
            privacy_extra=split_bundle_config(settings.desktop_privacy_extra),
            act_allowlist_extra=split_bundle_config(settings.desktop_act_allowlist_extra),
            # S10（R1）：perceive 可见范围对 act 对齐（默认空 = 不限制，零回归）
            see_allowlist=split_bundle_config(settings.desktop_see_allowlist),
            writes_enabled=bool(settings.desktop_operate_enabled),
            force_credential=str(settings.desktop_force_credential or ""),
            # M3（R1）：尊重宿主 EXEC_MODE 分级（默认空 = 不启用，零回归）
            exec_mode=str(settings.exec_mode or ""),
            exec_allowlist=split_bundle_config(settings.exec_allowlist),
        ),
    )


def _register_basic_tools(register_basic: Any, settings: Any = None) -> None:
    """基础只读/结构工具注册。

    - EVO-20260817: 代码结构概览（AST 索引，最高 ROI 能力工具——大项目定位提速）
    - present_files: 产物面板可点击打开/预览
    - DESIGN-20261030 §5.3 C9/FR-11: write scope 只读观测（有效 scope / 已写路径 /
      越界计数；纯只读零副作用）
    - DESIGN-20261107 §D14: peer 控制端四工具（仅 LFL_PEER_ENABLED=1 时注册）

    放在模块级 helper 而非 build_engine 内联：build_engine 是 2151 行历史巨函数，
    其函数体行数受 R9 棘轮"只降不升"约束（tests/guards/function_size_baseline.json），
    新增工具注册不得抬高该红线。
    """
    register_basic("inspect_code", InspectCodeTool())
    register_basic("present_files", PresentFilesTool())
    register_basic("verify_path_scope", VerifyPathScopeTool())
    register_basic("workspace_recovery_status", WorkspaceRecoveryStatusTool())
    if settings is not None and getattr(settings, "peer_enabled", False):
        from llm_loop.tools.builtin.peer_tools import build_peer_tools

        for _name, _tool in build_peer_tools(settings).items():
            register_basic(_name, _tool)


def _attach_dialog_probes(perceive_tool: Any, operation_tool: Any, actuator: Any) -> None:
    """R5：把只读 dialog 探针接到观察面与门控面（adapter 侧经构造参数单独注入）。

    探针只读会话已知状态（不产生 CDP mutation）；dialog 打开时让 perceive/operate
    免于支付注定失败的 20s 捕获超时。
    """
    probe = actuator.dialog_state
    perceive_tool.attach_dialog_state_probe(probe)
    operation_tool.attach_dialog_state_probe(probe)


def _wire_coordination_sources(correction_ctx: Any, engine: Any, subagent_runner: Any, job_registry: Any, registry: Any) -> None:
    """把三个只读事实源接到装配点（engine 拓扑面 + coordination_status 的 running 段）.

    DESIGN-20261103 §6.4 N1。设计稿里的 ``from llm_loop.subagent import get_runner``
    不存在（E11），本层也没有 runner/job 全局访问器 → 统一由装配点注入；
    未装配时该段显式 degraded，而不是伪造空列表。

    从 ``build_engine`` 抽出来是为了守住函数行数棘轮：build_engine 已在 2149 行的
    基线上，再塞几行会让门禁变红。
    """
    engine.subagent_runner = subagent_runner
    correction_ctx.subagent_runner = subagent_runner
    correction_ctx.job_registry = job_registry
    registry.add_session_cancel_hook(subagent_runner.cancel_parent)
    registry.add_async_obligation_hook(subagent_runner.pending_obligations)


def _wire_host_review_and_verify(
    registry: Any, host_review: Any, runner: Any, settings: Settings,
    escalation_store: EscalationStore, engine: Any,
) -> None:
    """One Host-owned wiring point; keep build_engine's frozen size unchanged."""
    host_review.attach_runner(runner)
    registry.register(ReviewAdmissionTool(host_review))
    # refresh_config resolves the RULE-AI-28 reviewer through the engine when it
    # runs (its executor is installed before this wiring).
    engine.host_review_admission = host_review
    authority = HostVerifyAuthority(
        audit_dir=settings.audit_dir,
        repo_root=settings._extra.get("runtime_root") or "",
        runner=runner,
        escalation_store=escalation_store,
        # Same operator-trusted reviewer identity as the RULE-AI-28 reviewer above.
        reviewer_models_raw=reviewer_models_configured(
            settings.model_roles_raw, settings.reviewer_models_raw
        ),
        code_review_authority=host_review,
    )
    engine.host_verify_authority = authority
    registry.register(MergeReviewStartTool(authority))
    registry.register(VerifyReceiptRequestTool(authority))


def _build_escalation_store(settings: Settings) -> EscalationStore:
    return EscalationStore(
        settings.audit_dir / "escalation_requests.json",
        goal_identity_getter=lambda sid: GoalStore(settings.audit_dir).active_identity(sid),
    )


def build_engine(
    settings: Settings,
    *,
    runtime_role: Literal["task", "learning"] = "task",
    workspace_root: str | None = None,
    overload_handoff_queue: Any | None = None,
) -> LoopEngine:
    """装配组件并返回 LoopEngine。

    ``task`` runtime（Web/Feishu/CLI）只生产 durable learning jobs；真正的
    Reflection consumer 仅由独立 ``learning`` runtime 启动。这样 Learning Plane
    保持脱离 Task completion critical path，也不会因 Web/Feishu 双进程而重复消费。
    """
    # ERC rollout is explicit.  ``off`` remains the default; shadow/enforce stores are only
    # constructed when the corresponding mode is requested.  No provider call occurs here.
    settings.ensure_dirs()

    # M47（design §5.1/§5.5）: 从注册表查思考支持（消除 _thinking_supported() 硬编码 deepseek.com）.
    # 当前模型不在注册表（如显式使用未注册的模型）→ 保持 LLMClient 默认（向后兼容）.
    # M48（design §5.3）: 注册表同时为 ModelClientPool 提供服务（路由/缓存/思考查询）。
    # P1-4（审计 #13）: resolve 失败不再静默吞掉——warning 如实告警（含用户配置的模型名与
    # 失败原因）+ config_status 暴露 model_registry_resolved=false, 让 AI 经
    # architecture_status 感知"模型配置未生效"（程序故障对 AI 可见原则）.
    thinking_supported: bool | None = None
    reasoning_capable: bool | None = None
    reasoning_control = "legacy"
    resolved_provider_id = ""
    model_registry_resolved = False
    # P1-8(2026-08-15): 默认模型支持 "provider/model" 全限定（如 kimi/k3-256k）——
    # 全限定 → 默认 client 按注册表 provider 参数装配（base_url/api_key 来自 provider 配置,
    # 模型名用裸名发送——OpenAI 兼容端点不接受全限定）; 裸名（如 deepseek-v4-flash）→
    # 保持 env 三件套（LLM_BASE_URL/LLM_API_KEY/LLM_MODEL, 零回归）。
    llm_params: dict | None = None
    try:
        from llm_loop.llm.providers import load_registry

        registry = load_registry(settings)
        provider_id, model_id = registry.resolve(settings.llm_model)
        resolved_provider_id = provider_id
        # 2026-09-04: history_max_chars=None 是“未配置独立全局 cap”的真实状态，
        # 不能在装配时冻结成默认模型的 100K/160K 预算；否则会话随后切换到更大窗口
        # 模型仍被启动模型的旧预算限制。None 保持 None，执行期由当前路由模型物理窗口
        # + output reserve/provider cap 决定。仅显式非法值仍做兼容纠错。
        if settings.history_max_chars is None:
            _limit: int | None = None
            try:
                _spec = registry.providers[provider_id].models.get(model_id)
                _limit = _spec.context if _spec else None
            except Exception:  # noqa: BLE001 — 窗口未知兜底旧默认
                _limit = None
            _budget, _note = converge_history_budget(None, model_window=_limit)
            if _note:
                logger.info(
                    "history_max_chars 未配置（无独立全局 cap）；%s，诊断预算=%d",
                    _note, _budget,
                )
            else:
                logger.info(
                    "history_max_chars 未配置（无独立全局 cap）；默认模型物理预算估算=%d 字符",
                    _budget,
                )
        else:
            _budget, _note = converge_history_budget(settings.history_max_chars, model_window=None)
            if _note:
                logger.warning("%s（当前生效: %d）", _note, _budget)
                # 非法输入兜底 → 写回纠错；合法显式 cap 原样保留。
                if _budget != settings.history_max_chars:
                    settings = dataclasses.replace(settings, history_max_chars=_budget)
        thinking_supported = registry.supports_thinking(provider_id, model_id)
        reasoning_capable, reasoning_control = registry.reasoning_contract(
            provider_id, model_id
        )
        model_registry_resolved = True
        if "/" in settings.llm_model:
            llm_params = registry.client_params(provider_id, model_id)
    except ValueError as exc:
        # 当前模型不在注册表 → 保持 LLMClient 默认（向后兼容 _thinking_supported）
        # P1-4: 不再静默吞错——如实告警（含模型名与失败原因）供人工/AI 排查
        logger.warning(
            "模型注册表 resolve 失败: 配置模型 '%s' 未生效（能力元数据按默认处理, "
            "可能致 thinking-mode 等模式错配）: %s",
            settings.llm_model,
            exc,
        )

    # RG-3B shadow observation: one bounded process-local recorder is shared by
    # the default client and every routed client. It is not an admission input.
    transport_observer = ShadowTransportRecorder()

    # LLM 客户端（全限定默认模型走注册表参数, 否则 env 三件套）
    llm = LLMClient(
        api_key=(llm_params or {}).get("api_key", settings.llm_api_key),
        base_url=(llm_params or {}).get("base_url", settings.llm_base_url),
        model=(llm_params or {}).get("model", settings.llm_model),
        timeout_s=(llm_params or {}).get("timeout_s", settings.llm_timeout_s),
        max_tokens=(llm_params or {}).get("max_tokens", settings.llm_max_tokens),
        # L02.1: 预算来源标签——registry 显式值原样；全局值区分 operator 显式配置
        # 与历史默认（数值契约不变，只让来源在请求装配处可核验）。
        max_tokens_source=(
            (llm_params or {}).get("max_tokens_source")
            or (
                SOURCE_CLIENT_EXPLICIT
                if (llm_params or {}).get("max_tokens") is not None
                else (
                    SOURCE_GLOBAL_EXPLICIT
                    if getattr(settings, "llm_max_tokens_explicit", False)
                    else SOURCE_GLOBAL_DEFAULT
                )
            )
        ),
        wire_protocol=(
            (llm_params.get("wire_protocol") or "openai")
            if llm_params is not None
            else settings.llm_wire_protocol
        ),
        trust_env=settings.llm_trust_env,
        retry_disconnect=settings.llm_retry_disconnect,
        anthropic_cache_control=settings.anthropic_cache_control,
        guard_hit_telemetry=settings.cache_guard_hit_telemetry,
        # M20 THK-01: 思考参数装配一次，三条 LLM 路径统一受益（VAL-02）
        thinking_mode=settings.thinking_mode,
        reasoning_effort=settings.reasoning_effort,
        reasoning_effort_map=(llm_params or {}).get("reasoning_effort_map"),
        reasoning_efforts=(llm_params or {}).get("reasoning_efforts"),
        reasoning_default_effort=(llm_params or {}).get("reasoning_default_effort"),
        # M47 §5.5: 元数据驱动的思考支持判定（None 时退回硬编码，向后兼容）
        thinking_supported=thinking_supported, reasoning_capable=reasoning_capable,
        reasoning_control=reasoning_control,
        provider=resolved_provider_id,
        send_tool_choice=bool((llm_params or {}).get("send_tool_choice", True)),
        reasoning_split=bool((llm_params or {}).get("reasoning_split", False)),
        transport_observer=transport_observer,
        guard_audit_file=Path(settings.data_dir).resolve() / "audit" / "guarded_requests.jsonl",
    )

    # M48（design §5.3）: 模型客户端路由池（会话级 model_override 路由 + provider 级缓存）
    # 未配置 MODEL_PROVIDERS（仅 L0 单 provider 合成）→ 池仅有默认 client，行为与现状一致
    # M49（design §5.4）: 注入 MODEL_FALLBACKS 原始字符串，池在 fallback_candidates() 中按需解析
    from llm_loop.llm.pool import ModelClientPool
    from llm_loop.llm.web_provider_registration import (  # r9-import-exempt: plugin
        load_web_client_factories,
    )

    # web-carveout M3（D2/D3）：外部 web client 构造器改由外部注册模块供给
    # （importlib 动态加载，失败分级见 web_provider_registration）；仅注册
    # 目录内实际生效的 model ref（effective_refs 过滤语义与旧硬编码段一致）。
    external_client_factories: dict[str, Any] = {}
    effective_refs = {
        f"{pid}/{mid}"
        for pid, provider_spec in registry.providers.items()
        for mid in provider_spec.models
    }
    for model_ref, builder in load_web_client_factories(
        settings, transport_observer=transport_observer
    ).items():
        if model_ref in effective_refs:
            external_client_factories[model_ref] = builder

    model_pool = ModelClientPool(
        registry=registry,
        default_client=llm,
        model_fallbacks_raw=settings.model_fallbacks_raw, model_roles_raw=settings.model_roles_raw,
        base_timeout_s=settings.llm_timeout_s,
        base_max_tokens=settings.llm_max_tokens,
        transport_observer=transport_observer,
        guard_audit_file=Path(settings.data_dir).resolve() / "audit" / "guarded_requests.jsonl",
        external_client_factories=external_client_factories,
    )

    # 存储（记忆 + 压缩档案 + 会话 + fail-open恢复备份）
    from llm_loop.recovery.backup import BackupStore

    memory = MemoryStore(settings.memory_dir)
    backup_store = BackupStore(settings.recovery_dir)
    # INJECTION-GOVERNANCE R8.5: resolved episodes require a durable retrieval
    # surface independent from ArchiveStore compaction/GC. Session ids already
    # live in one global identity namespace, so a data-dir scoped store is safe.
    episode_store = EpisodeStore(Path(settings.data_dir) / "episodes")

    def archive_known_session_id(session_id: str) -> bool:
        """legacy flat archive段的外部owner证据；无法判定时按已占用处理。"""
        base = Path(settings.sessions_dir)
        if Path(session_id).name != session_id:
            return True
        if (base / ".identity" / f"{session_id}.json").is_file():
            return True
        if (base / f"{session_id}.json").is_file():
            return True
        try:
            for child in base.iterdir():
                if child.name == ".identity" or not child.is_dir():
                    continue
                if (child / f"{session_id}.json").is_file():
                    return True
        except OSError:
            return True
        return False

    archive = (
        ArchiveStore(
            settings.archive_dir,
            segment_bytes=settings.archive_segment_bytes,
            known_session_id_fn=archive_known_session_id,
        )
        if settings.archive_enabled
        else None
    )
    # R7: 启动时清理一次过期/超量档案（fail-open，不影响启动）
    if archive is not None:
        try:
            gc_result = archive.cleanup(
                max_entries=settings.archive_max_entries,
                ttl_days=settings.archive_ttl_days,
            )
            if gc_result.get("pruned_entries", 0) > 0:
                logger.info(
                    "档案 GC: 清理 %s 条目 / %s 文件",
                    gc_result["pruned_entries"],
                    gc_result["pruned_files"],
                )
        except Exception:  # noqa: BLE001 — GC 失败不影响启动
            logger.warning("档案 GC 启动清理失败（fail-open）", exc_info=True)
    event_store = _build_event_store(settings)
    # RG-3D: global SQLite state is a rebuildable cross-session projection only.
    # EventStore remains the durable SoT; startup never scans historical sessions.
    provider_settlement_projection_index = ProviderSettlementProjectionIndex(
        settings.audit_dir / "resource_governor" / "provider_settlement_projection.sqlite3"
    )
    # RG-3C: EventStore is the durable shadow settlement SoT. The RG-3B
    # recorder only writes normalized mechanical facts into this journal.
    provider_call_settlement_journal = ProviderCallSettlementJournal(
        event_store, projection_sink=provider_settlement_projection_index
    )
    transport_observer.set_settlement_journal(provider_call_settlement_journal)

    def identity_history_exists(session_id: str) -> bool:
        if archive is None:
            return False
        return int(archive.stats(session_id).get("archived_count", 0)) > 0

    def external_resource_delete_blocker(session_id: str) -> str | None:
        """ST2-D0: fence unfinished execution facts; delete never auto-cancels/reclaims."""
        sid = _validate_session_id(session_id)
        from llm_loop.core.external_execution import ExternalExecutionJournal

        durable = ExternalExecutionJournal(event_store).nonterminal(sid)
        local = JobRegistry.instance().active_for_session(sid)
        job_ids = sorted({state.job_id for state in durable} | {entry.id for entry in local})
        if not job_ids:
            return None
        visible = ", ".join(job_ids[:3])
        suffix = "…" if len(job_ids) > 3 else ""
        return (
            f"会话仍拥有 {len(job_ids)} 个未终态外部执行（{visible}{suffix}）；"
            "为保留执行归属/终态事实，拒绝物理删除。请先等待结束或显式终止后重试。"
        )

    def delete_session_sidecars(session_id: str) -> None:
        sid = _validate_session_id(session_id)
        if archive is not None:
            archive.delete_session(sid)
        backup_store.delete_source(sid, target_type="session")
        delete_feedback_for_session(Path(settings.data_dir) / "feedback.jsonl", sid)
        long_answer_dir = Path(settings.data_dir) / "audit" / "long_answers" / sid
        if long_answer_dir.is_symlink():
            long_answer_dir.unlink()
        elif long_answer_dir.exists():
            shutil.rmtree(long_answer_dir)
        # Evidence ownership outlives the current rollout mode.  Deleting a session while
        # EVIDENCE_MODE=off must still retire any records created by a previous shadow/enforce run.
        evidence_root = settings.evidence_dir
        if (evidence_root / "ledger").exists():
            from llm_loop.memory.evidence import BlobStore, EvidenceLedgerStore
            from llm_loop.memory.evidence_legacy import EvidenceLifecycle

            EvidenceLifecycle(
                BlobStore(evidence_root / "blobs"),
                EvidenceLedgerStore(evidence_root / "ledger"),
            ).delete_session(sid)
        # Model-authored synopses never widen beyond the producing session, even when
        # their cited source is workspace-scoped. Session deletion retires those
        # derived records and safely GCs source snapshots that no remaining record uses.
        SynopsisStore(settings.data_dir).delete_session(sid)

    session_store = SessionStore(
        settings.sessions_dir,
        event_store=event_store,
        read_path_source=getattr(settings, "read_path_source", "session_json"),
        identity_root=settings.sessions_dir,
        identity_history_exists_fn=identity_history_exists,
        delete_sidecars_fn=delete_session_sidecars,
        delete_resource_blocker_fn=external_resource_delete_blocker,
        leak_data_dir=settings.data_dir,
    )

    # EVO-20260917-abdb3247 P0: 注入观测 ledger 路径绑定（跟随运行时 data_dir；fail-open）
    with suppress(Exception):
        from llm_loop.knowledge.injection_ledger import configure

        configure(Path(settings.data_dir) / "audit")

    # 提权闭环（EVO-20260923-c58a0bb1 accepted + 用户批准 2026-09-23）:
    # 灾难硬阻断 → escalation_request → web 弹窗人工审批 → 一次性令牌定向放行。
    # 存储与 web 面板共用同一 data/audit 文件（flock 跨进程安全）。
    _escalation_store = _build_escalation_store(settings)

    # 工具注册表（3 基础工具 + 自省/修正/检索工具）
    registry = ToolRegistry(
        tool_timeout_s=settings.tool_timeout_s,
        max_output_chars=settings.tool_max_output_chars,
        # EVO-20260822-b3e7105e: local 模型预算联动收紧参数（默认 0=未启用，云端零回归）
        archive_store=archive,  # T22: 超长工具结果另存
        exec_mode=settings.exec_mode,  # EVO-20260810-2549e9b6: EXEC_MODE 命令分级
        exec_allowlist=settings.exec_allowlist,
        memory_store=memory,  # EVO-d78b270c: 经验驱动注入（M41 升级，失败回执检索经验库）
        tool_guidance_mode=settings.tool_runtime.tool_guidance,
        approval_audit_path=settings.audit_dir / "approval_audit.jsonl",  # T5a: 审批审计落盘
        safety_audit_dir=settings.audit_dir,  # P0-1: 灾难性阻断审计 safety_blocks.jsonl
        managed_service_guard=ManagedServiceMutationGuard(settings.data_dir),
        escalation_store=_escalation_store,  # 提权闭环（None=纯 fail-closed 零回归）
    )
    # EW2-A: background external executions keep process-local handles, while the
    # shared EventStore owns durable launch/terminal/cancel facts.  Session cancellation
    # only signals currently local handles; normal model final remains unaffected.
    # P0-B Host-owned review gate, in-memory admission only. Reviewer is attached
    # after the real SubAgentRunner has been built below.
    _host_review = _configure_review_admission(registry, event_store, settings)

    _job_registry = JobRegistry.instance()
    _job_registry.configure(
        event_store=event_store,
        data_dir=settings.data_dir,
        max_concurrent=settings.tool_runtime.job_max_concurrent,
    )
    registry.add_session_cancel_hook(_job_registry.cancel_session)

    # Phase3 M3（G3）：副作用登记面（只登记不撤销；撤销仍走上面的既有 hook）。
    # 生产装配启用；tests/conftest.py 装配不 configure（内存模式），差异由
    # M3 测试显式对齐（M0 报告审查修订版 §4「装配一致性」项）。
    SideEffectRegistry.instance().configure(str(settings.data_dir))

    _register_runtime_event_predicates(settings.data_dir)

    # ERC v1.1 rollout: explicit opt-in only.  Default ``off`` creates no Evidence store
    # and installs no hook.  ``shadow`` dual-writes legacy bytes; ``enforce`` performs
    # capture-before-projection and emits a bounded recovery capsule.
    _legacy_evidence_migrate_workspace_fn: Callable[[str], object] | None = None
    task_evidence_verifier: Any | None = None
    evidence_blobs: Any | None = None
    evidence_ledger: Any | None = None
    evidence_owner_resolver: Callable[[], Any] | None = None
    if settings.evidence_mode in {"shadow", "enforce"}:
        from llm_loop.memory.evidence import (
            BlobStore,
            EvidenceCapture,
            EvidenceLedgerStore,
            OwnerScope,
            ProjectionEngine,
        )

        evidence_root = settings.evidence_dir
        evidence_blobs = BlobStore(evidence_root / "blobs")
        evidence_ledger = EvidenceLedgerStore(evidence_root / "ledger")
        evidence_capture = EvidenceCapture(evidence_blobs, evidence_ledger)

        def _evidence_owner_for_session(session_id: str) -> OwnerScope:
            if not session_id:
                raise RuntimeError("evidence capture 缺少 current session id")
            return OwnerScope(
                workspace_id=os.path.abspath(workspace_base()),
                session_id=session_id,
            )

        def _evidence_owner() -> OwnerScope:
            sid = current_session_id.get()
            return _evidence_owner_for_session(sid)

        evidence_owner_resolver = _evidence_owner

        task_evidence_verifier = TaskEvidenceVerifier(
            evidence_blobs,
            evidence_ledger,
            owner_resolver=_evidence_owner,
        )

        if settings.evidence_mode == "shadow":
            from llm_loop.tools.evidence_shadow import EvidenceShadowRecorder

            registry.set_evidence_shadow_hook(
                EvidenceShadowRecorder(evidence_capture, owner_resolver=_evidence_owner)
            )
            logger.info(
                "Evidence Recoverability shadow dual-write 已启用（不改变 prompt/tool 可见输出）"
            )
        else:
            from llm_loop.memory.evidence import (
                Coverage,
                EvidenceFreshness,
                EvidenceRef,
                EvidenceSearch,
                ManifestProjector,
                Provenance,
                SourceIdentity,
                SourceKind,
                SourceVersionPolicy,
                make_capture_request,
                render_recovery_manifest,
            )
            from llm_loop.tools.evidence_enforce import EvidenceEnforcer
            from llm_loop.tools.evidence_source_resolver import EvidenceSourceResolver
            from llm_loop.tools.evidence_tools import (
                EvidenceListTool,
                EvidenceReadTool,
                EvidenceSearchTool,
                SearchArchiveCompatTool,
            )

            evidence_freshness = EvidenceFreshness(evidence_ledger)
            evidence_search = EvidenceSearch(evidence_blobs, evidence_ledger)
            evidence_manifest = ManifestProjector(evidence_ledger)
            # R05/T05: only the production assembly upgrades read_file's exact selected
            # range from the generic 5K Evidence excerpt budget to the runtime's real
            # per-result hard cap. Frozen/manual Evidence harnesses retain their historical
            # projection contract unless they opt in explicitly.
            registry.set_exact_read_projection_budget(settings.tool_max_output_chars)
            registry.set_evidence_enforcer(
                EvidenceEnforcer(
                    evidence_capture,
                    projection=ProjectionEngine(),
                    owner_resolver=_evidence_owner,
                    projection_budget_chars=min(settings.tool_max_output_chars, 5000),
                    capsule_mode=settings.tool_runtime.evidence_capsule,
                )
            )
            registry.set_evidence_source_resolver(
                EvidenceSourceResolver(
                    evidence_ledger,
                    freshness=evidence_freshness,
                    owner_resolver=_evidence_owner,
                    # R8.24-C C-D9: 复用命中内联正文所需 blob 面 + 内联预算（与 enforcer
                    # projection budget 同源）；缺 blob 面时命中如实 failure（不静默吞正文）。
                    blobs=evidence_blobs,
                    # read_file Evidence reuse follows the same selected-range contract as
                    # a physical read; the existing registry hard cap remains authoritative.
                    inline_budget_chars=settings.tool_max_output_chars,
                )
            )
            registry.register(
                EvidenceReadTool(
                    evidence_blobs,
                    evidence_ledger,
                    freshness=evidence_freshness,
                    owner_resolver=_evidence_owner,
                )
            )
            registry.register(
                EvidenceSearchTool(
                    evidence_search,
                    freshness=evidence_freshness,
                    owner_resolver=_evidence_owner,
                )
            )
            registry.register(
                SearchArchiveCompatTool(
                    evidence_search,
                    freshness=evidence_freshness,
                    owner_resolver=_evidence_owner,
                )
            )
            registry.register(
                EvidenceListTool(
                    evidence_ledger,
                    freshness=evidence_freshness,
                    owner_resolver=_evidence_owner,
                    recovery_manifest_provider=lambda limit: _evidence_manifest_provider(limit),
                )
            )

            def _evidence_manifest_provider(limit: int) -> str:
                owner = _evidence_owner()
                manifest = evidence_manifest.build_recent(owner=owner, limit=max(1, limit))
                for entry in manifest.entries:
                    evidence_freshness.refresh(owner=owner, evidence_ref=entry.evidence_ref)
                return render_recovery_manifest(
                    evidence_manifest.build_recent(owner=owner, limit=max(1, limit))
                )

            def _capture_compressed_history(
                session_id: str, msg, msg_seq: int | None, archive_id: str | None
            ) -> str | None:
                owner = _evidence_owner_for_session(session_id)
                # A history envelope includes protocol state that plain content refs do not.
                envelope = msg.role == "assistant" and bool(msg.tool_calls or msg.reasoning_content or (msg.metadata or {}).get("provider_replay"))
                source_text = (
                    json.dumps({"kind": "archived_assistant_message", "message": msg.to_llm_dict()},
                               ensure_ascii=False, sort_keys=True)
                    if envelope else msg.content
                )
                existing = "" if envelope else str((msg.metadata or {}).get("evidence_ref", "") or "")
                if existing:
                    try:
                        existing_ref = EvidenceRef(existing)
                        evidence_ledger.require_authorized(owner, existing_ref)
                        return existing_ref.ref
                    except Exception:  # noqa: BLE001 - invalid/stale metadata falls through to capture
                        logger.debug(
                            "compressed message evidence_ref 无法复用，重新建立记录", exc_info=True
                        )
                if msg.tool_call_id and not envelope:
                    for prior in evidence_ledger.find_by_tool_call_id(owner, msg.tool_call_id):
                        if not msg.tool_name or prior.tool_name == msg.tool_name:
                            return prior.evidence_ref.ref
                digest = hashlib.sha256(
                    f"{msg.role}\0{msg.tool_call_id or ''}\0{msg.content}".encode()
                ).hexdigest()
                if msg_seq is not None:
                    stable_capture_id = f"history-envelope-msg:{msg_seq}" if envelope else f"history-msg:{msg_seq}"
                    source_slot = str(msg_seq)
                elif archive_id:
                    stable_capture_id = f"history-archive:{archive_id}"
                    source_slot = archive_id
                else:
                    # `Message.ts` is persisted session identity.  Include it so two distinct
                    # observations with identical text do not collapse into one logical record,
                    # while provider replay of the same Message remains deterministic.
                    ts_ns = int(float(getattr(msg, "ts", 0.0) or 0.0) * 1_000_000_000)
                    stable_capture_id = f"history-ts:{ts_ns}:{msg.role}:{digest}"
                    source_slot = f"ts-{ts_ns}"
                acquired_at = datetime.fromtimestamp(float(getattr(msg, "ts", 0.0) or 0.0), UTC)
                result = evidence_capture.capture(
                    make_capture_request(
                        owner=owner,
                        stable_capture_id=stable_capture_id,
                        raw_observation=source_text,
                        acquired_at=acquired_at,
                        tool_name=msg.tool_name or f"history_{msg.role}",
                        tool_call_id=msg.tool_call_id,
                        source=SourceIdentity(
                            kind=SourceKind.CONVERSATION,
                            locator=f"conversation:{msg.role}:{source_slot}",
                            version_policy=SourceVersionPolicy.SNAPSHOT_ONLY,
                        ),
                        coverage=Coverage(
                            unit="message", start=0, end_exclusive=None, source_complete=True
                        ),
                        provenance=Provenance(
                            producer="history_compression",
                            authority="session_message",
                            scope=msg.role,
                        ),
                    )
                )
                return result.evidence_ref.ref

            registry.set_evidence_manifest_provider(_evidence_manifest_provider)
            registry.set_evidence_history_capture_hook(_capture_compressed_history)

            from llm_loop.memory.evidence_legacy import LegacySidecarMigrator

            def _migrate_legacy_evidence_for_workspace(workspace_root: str) -> object:
                return LegacySidecarMigrator(
                    data_dir=settings.data_dir,
                    sessions=session_store,
                    capture=evidence_capture,
                    ledger=evidence_ledger,
                    workspace_id=os.path.abspath(workspace_root),
                ).migrate_all()

            _legacy_evidence_migrate_workspace_fn = _migrate_legacy_evidence_for_workspace
            logger.info(
                "Evidence Recoverability enforce 已启用（capture-before-projection + read/search/list + manifest）"
            )

    # EVO-20260813-9ced1f4c: 工具执行瀑布装配（默认全关零回归；开关经 .env 启用）
    from llm_loop.tools.pipeline import PipelineConfig, ToolExecutionPipeline

    _pipe_cfg = PipelineConfig(
        enabled=settings.tool_pipeline_enabled,
        materialize=settings.tool_materialize_enabled,
    )
    if _pipe_cfg.enabled:
        registry.set_pipeline(ToolExecutionPipeline(_pipe_cfg))
        logger.info(
            "工具执行瀑布已启用 materialize=%s guard=%s",
            _pipe_cfg.materialize,
            _pipe_cfg.guard,
        )
    # R1(2026-08-14): 基础工具注册统一走下方 `_register_basic`（RUN_MODE hidden 过滤生效；
    # 此处不再重复注册——历史残留双注册导致重名覆盖告警 + minimal 模式过滤失效）
    # EVO-20260814 P1-A: RUN_MODE 装配（creative 放宽默认参数）
    _run_mode = getattr(settings, "run_mode", "standard")
    _hidden = _run_mode_hidden(_run_mode)
    if _run_mode == "creative":
        _tool_timeout = settings.tool_timeout_s * 1.5
        _max_output = settings.tool_max_output_chars * 2
    else:
        _tool_timeout = settings.tool_timeout_s
        _max_output = settings.tool_max_output_chars

    def _register_basic(name: str, tool: Any) -> None:
        if name not in _hidden:
            registry.register(tool)

    # EW2-C: one workspace-scoped immutable artifact store is shared by deterministic
    # file producers and readers.  It records only exact bytes/path/hash/owner facts.
    try:
        _artifact_store: WorkspaceArtifactStore | None = WorkspaceArtifactStore(settings.data_dir)
    except OSError:
        # Artifact identity is a continuity aid, not permission to make the whole
        # runtime unavailable.  Tools remain usable and report ref unavailability.
        _artifact_store = None
        logger.warning("workspace artifact store unavailable; artifact refs disabled", exc_info=True)
    _file_service = FileService(
        artifact_store=_artifact_store,
        lock_root=Path(settings.data_dir) / "file_locks",
    )
    _file_effect_query = FileEffectQueryService(event_store)
    _human_file_operations = HumanFileOperationService(
        session_store=session_store,
        event_store=event_store,
        file_service=_file_service,
        query_service=_file_effect_query,
    )
    _register_basic(
        "read_file",
        ReadFileTool(artifact_store=_artifact_store, file_service=_file_service),
    )
    try:
        _attachment_store_for_tools = AttachmentStore(settings.data_dir)
    except OSError:
        _attachment_store_for_tools = None
        logger.warning("attachment store unavailable; read_attachment disabled", exc_info=True)
    if _attachment_store_for_tools is not None:
        _register_basic("read_attachment", ReadAttachmentTool(_attachment_store_for_tools))

    # Long-source synopsis substrate: exact source identity/integrity is program-owned;
    # synopsis text remains model-authored. No automatic producer or prompt injection.
    _synopsis_store = SynopsisStore(settings.data_dir)

    def _resolve_synopsis_source(source_ref: str) -> SourceSnapshot:
        ref = str(source_ref or "").strip()
        scope = runtime_workspace_base()
        sid = current_session_id_ctx.get()
        if ref.startswith("attachment://"):
            if _attachment_store_for_tools is None:
                raise SynopsisError("attachment store 当前不可用。")
            record, text = _attachment_store_for_tools.ensure_full_text(
                ref, workspace_scope=scope
            )
            return SourceSnapshot(
                source_ref=ref,
                source_kind="attachment",
                text=text,
                source_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                source_chars=len(text),
                source_complete=record.extraction_complete,
                representation=record.extraction_kind or "attachment_text",
                access_scope="workspace",
                origin_sha256=record.sha256,
            )
        if ref.startswith("artifact://v1/"):
            if _artifact_store is None:
                raise SynopsisError("artifact store 当前不可用。")
            snapshot, data = _artifact_store.hydrate(ref, workspace_scope=scope)
            text = data.decode("utf-8", errors="replace")
            return SourceSnapshot(
                source_ref=ref,
                source_kind="artifact",
                text=text,
                source_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                source_chars=len(text),
                source_complete=True,
                representation="artifact_utf8_text",
                access_scope="workspace",
                origin_sha256=snapshot.record.sha256,
            )
        if ref.startswith("evidence://v1/"):
            if evidence_blobs is None or evidence_ledger is None or evidence_owner_resolver is None:
                raise SynopsisError("Evidence store 当前不可用。")
            owner = evidence_owner_resolver()
            evidence_ref = EvidenceRef(ref)
            try:
                record = evidence_ledger.require_authorized(owner, evidence_ref)
                text = evidence_blobs.read_text(record.blob_ref)
            except EvidenceError as exc:
                raise SynopsisError("Evidence source 当前不可访问或完整性校验失败。") from exc
            return SourceSnapshot(
                source_ref=ref,
                source_kind="evidence",
                text=text,
                source_sha256=record.blob_ref.sha256,
                source_chars=len(text),
                source_complete=bool(record.coverage.source_complete),
                representation="evidence_exact_observation",
                access_scope="session",
                origin_sha256=record.blob_ref.sha256,
            )
        if ref.startswith("truncated:"):
            if not sid:
                raise SynopsisError("truncated source 缺少当前 session。")
            offset = 0
            chunks: list[str] = []
            exact = False
            while True:
                page = episode_store.hydrate_truncated(
                    sid, ref, offset=offset, max_chars=100_000
                )
                if page is None:
                    raise SynopsisError("truncated source 不存在或当前 session 无权访问。")
                total = int(page.get("total_chars") or 0)
                if total > MAX_SOURCE_SNAPSHOT_CHARS:
                    raise SynopsisError(
                        f"source 超过 synopsis snapshot 物理上限 {MAX_SOURCE_SNAPSHOT_CHARS} chars。"
                    )
                chunks.append(str(page.get("content") or ""))
                exact = bool(page.get("exact_artifact"))
                next_offset = page.get("next_offset")
                if next_offset is None:
                    break
                next_int = int(next_offset)
                if next_int <= offset:
                    raise SynopsisError("truncated source 分页未前进。")
                offset = next_int
            text = "".join(chunks)
            return SourceSnapshot(
                source_ref=ref,
                source_kind="truncated",
                text=text,
                source_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                source_chars=len(text),
                # The exact bytes captured before interruption are complete as a
                # snapshot, but the underlying generation itself was interrupted.
                source_complete=False,
                representation=(
                    "provider_partial_exact_artifact" if exact else "legacy_truncated_tail"
                ),
                access_scope="session",
                origin_sha256=str(page.get("partial_sha256") or ""),
            )
        raise SynopsisError("source_ref scheme 不受 synopsis exact-source contract 支持。")

    _register_basic(
        "source_synopsis",
        SourceSynopsisTool(_synopsis_store, _resolve_synopsis_source),
    )
    _register_basic("task_state", TaskStateTool(session_store, event_store, data_dir=settings.data_dir))
    # EVO-20260820-5d0a7b99: 图像转结构化文本证据（元信息 + 内容识别，借鉴 DSH rc.8 工具层视觉）
    _register_basic("read_image", ReadImageTool())
    _register_desktop_perceive(_register_basic, settings)  # M3 桌面感知 + M4 桌面窄操作（D0-A′；写默认关）
    # EVO-20260912-10818cb5: smx 感知层 opt-in（wait 谓词轮询 + snapshot/diff + 回执查询；
    # 执行面不并入，维持经 execute_command；LFL_SMX_PERCEIVE 为空 → 不注册）
    if settings.smx_perceive_path:
        _register_basic(
            "smx_perceive", SmxPerceiveTool(
                smx_path=settings.smx_perceive_path,
                data_dir=settings.data_dir,
                max_wait_s=max(1.0, float(settings.tool_timeout_s) - 5.0),
            ),
        )
    # EVO-20261121-efa320ab: CDP 端点可达性探针（只读 loopback 元信息）。
    # 命名刻意**不进入 browser_* 家族**：既有能力身份契约（provider-visible browser 面
    # 恰好一只眼 browser_perceive + 一只手 browser_operate）由测试锁定且不因本探针放宽——
    # 本探针读不到页面、不能写页面，只是「端点存在吗/可达吗」的环境诊断。
    # 与下方 browser 工具的显式 opt-in 门禁并列而非替代：不改配置、不启动浏览器。
    _register_basic("cdp_probe", CdpProbeTool())
    # SMC Browser cognition-preserving surface: explicit loopback CDP opt-in only.
    # Provider-visible Browser capabilities are deliberately collapsed to `browser_perceive`
    # (read-only sensing/wait) and, when writes are enabled, `browser_operate`
    # (one direct mutation). Typed waits/action/semantic_execute remain internal mechanics.
    if settings.browser_perception_cdp_url:
        # S2 三级授权门（DESIGN-20261005 v4 §4.2）：默认档永远放行（行为与之前字节级一致）；
        # real 档缺 ACK/格式坏/过期/键非法 ⇒ 拒绝注册全部 browser 工具（fail-closed）。
        _profile_decision = evaluate_profile_class(
            settings.browser_profile_class,
            settings.browser_real_profile_ack,
            settings.browser_real_profile_paths,
            settings.browser_attestation_mode,
        )
        if not _profile_decision.allowed:
            logger.warning(
                "browser tools NOT registered: profile class gate refused: %s",
                _profile_decision.reason,
            )
        else:
            if _profile_decision.profile_class == "real":
                if _profile_decision.ack is None:
                    # 门禁判定与 ack 缺失不一致：如实警告；下方 permit/deny 逻辑已
                    # 用 deny_real 兜底（`and _profile_decision.ack` 条件）。
                    logger.warning(
                        "browser tools registered at profile_class=real but ack "
                        "missing (inconsistent gate decision); binding policy will "
                        "fall back to deny_real"
                    )
                else:
                    logger.info(
                        "browser tools registered at profile_class=real (ack_digest=%s, "
                        "attestation_mode=%s) — real 档审计注记将出现在回执",
                        ack_digest(_profile_decision.ack),
                        _profile_decision.attestation_mode,
                    )
            _browser_profile_annotation = annotation_for(_profile_decision)
            # S3a（v4-G3）：两 host 共享同一绑定协调器——首个绑定的 host 冻结
            # browser ws UUID+target+ws url 三元组，另一 host 新建绑定时必须全匹配，
            # 否则拒绝（感知/执行不得落在两个不同 Chrome 上）。
            _browser_channel = BrowserChannelBindingCoordinator()
            # S3b（R3 attestation，S0 结论 ②）：class=real+ACK ⇒ permit_real(ack_digest)；
            # 其余一律 deny_real（fail-closed）。mode=shadow|enforce 显式两态。
            # attest 闭包带 PATHS 语义（空=内置树；none=全判 real；非空=内置∪追加）。
            _browser_policy = (
                BindingPolicy.permit_real(
                    ack_digest(_profile_decision.ack),
                    mode=_profile_decision.attestation_mode,
                )
                if _profile_decision.profile_class == "real" and _profile_decision.ack
                else BindingPolicy.deny_real(mode=_profile_decision.attestation_mode)
            )
            _browser_attest_paths_raw = settings.browser_real_profile_paths

            def _browser_attest(debug_base_url: str) -> AttestationVerdict:
                return attest_debug_url(debug_base_url, _browser_attest_paths_raw)

            # 建绑 attestation 落盘首记录（BrowserPerceptionStore root/attestation.json，0600）
            _browser_store_root = Path(settings.data_dir) / "browser_perception"

            def _record_browser_attestation(binding) -> None:
                try:
                    _browser_store_root.mkdir(parents=True, exist_ok=True)
                    record = {
                        "kind": "browser_channel_attestation",
                        "browser_ws_uuid": binding.browser_ws_uuid,
                        "target_id": binding.target_id,
                        "verdict": binding.verdict,
                        "argv_sha256": binding.argv_sha256,
                        "checked_at": binding.checked_at,
                        "recorded_at": time.time(),
                    }
                    target_file = _browser_store_root / "attestation.json"
                    tmp_file = target_file.with_suffix(".json.tmp")
                    tmp_file.write_text(
                        json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8"
                    )
                    os.chmod(tmp_file, 0o600)
                    tmp_file.replace(target_file)
                except Exception:  # noqa: BLE001 - 审计落盘失败不阻断绑定
                    logger.exception("browser attestation record write failed")

            _browser_channel.on_established(_record_browser_attestation)
            _browser_host = CdpReadOnlyBrowserHost(
                settings.browser_perception_cdp_url,
                target_id=settings.browser_perception_target_id,
                max_frame_bytes=settings.browser_cdp_max_frame_bytes,
                binding_coordinator=_browser_channel,
                binding_policy=_browser_policy,
                attest_fn=_browser_attest,
            )
            # EVO-20261007-11ae668f：显式换页协调器（两 host 原子换绑 + 只读页面清单）。
            # mutation actuator 在 action-enabled 分支内构造后经 attach_mutation_host 挂载。
            _browser_page_controller = BrowserPageBindingController(
                perception_host=_browser_host,
                mutation_host=None,
                coordinator=_browser_channel,
            )
            _browser_adapter = BrowserPerceptionAdapter(
                store=BrowserPerceptionStore(Path(settings.data_dir) / "browser_perception")
            )
            _browser_operation_receipt_store = BrowserSemanticOperationReceiptStore(
                Path(settings.data_dir) / "browser_semantic_operation"
            )
            _browser_perceive_tool = BrowserPerceiveTool(
                adapter=_browser_adapter,
                backend=_browser_host,
                session_id_getter=lambda: current_session_id_ctx.get(),
                exact_ref_hydrator=_browser_operation_receipt_store.hydrate,
                profile_annotation=_browser_profile_annotation,
                page_controller=_browser_page_controller,
            )
            _register_basic("browser_perceive", _browser_perceive_tool)
            # Mutation capability is independently opt-in.  Perception alone never grants
            # writes. 位于放行分支内：profile gate 拒绝 ⇒ browser_operate 一并不注册。
            if settings.browser_action_enabled:
                _browser_actuator = CdpBrowserMutationActuator(
                    settings.browser_perception_cdp_url,
                    target_id=settings.browser_perception_target_id,
                    max_frame_bytes=settings.browser_cdp_max_frame_bytes,
                    binding_coordinator=_browser_channel,
                    binding_policy=_browser_policy,
                    attest_fn=_browser_attest,
                    download_dir_provider=_browser_download_dir_provider(settings),  # M2-A B6
                )
                _browser_page_controller.attach_mutation_host(_browser_actuator)
                _browser_perceive_tool.attach_download_state_probe(_browser_actuator.download_state)  # M2-A B6
                # The review freezes real page text from the same read-only
                # capture backend; no model-supplied JSON can mint a PASS.
                _host_review.attach_browser_capture(_browser_host.capture)
                _browser_action_adapter = BrowserActionAdapter(
                    perception=_browser_adapter,
                    receipt_store=BrowserActionReceiptStore(Path(settings.data_dir) / "browser_action"),
                    capture_backend=_browser_host,
                    actuator=_browser_actuator,
                    dialog_state_probe=_browser_actuator.dialog_state,
                    # FR-1 local semantic guard (DESIGN-20261007): additive
                    # pre-dispatch gate. Collector is the host-bounded
                    # read-only probe; the switch stays explicit env-gated
                    # (default off = exact pre-FR-1 behavior).
                    guard_collector=_browser_host.collect_guard_observation,
                    guard_enabled=settings.browser_semantic_guard_enabled,
                    # FR-2 settle wait rides the same actuator channel;
                    # env-gated the same way (default off = pre-FR-2 behavior).
                    settle_enabled=settings.browser_dispatch_settle_enabled,
                    # FR-5b inline diff summary on terminal receipts, env-gated
                    # the same way (default off = pre-FR-5b byte-identical).
                    receipt_diff_summary_enabled=settings.browser_receipt_diff_summary_enabled,
                    receipt_diff_summary_cap=settings.browser_receipt_diff_summary_cap,
                    review_authorizer=_host_review.check_browser,
                )
                _browser_semantic_execute = BrowserSemanticExecuteTool(
                    perception=_browser_adapter,
                    action_adapter=_browser_action_adapter,
                    session_id_getter=lambda: current_session_id_ctx.get(),
                )
                _browser_semantic_operation_tool = BrowserSemanticOperationTool(
                    perception=_browser_adapter,
                    capture_backend=_browser_host,
                    semantic_execute=_browser_semantic_execute,
                    receipt_store=_browser_operation_receipt_store,
                    session_id_getter=lambda: current_session_id_ctx.get(),
                    page_controller=_browser_page_controller,
                )
                _attach_dialog_probes(_browser_perceive_tool, _browser_semantic_operation_tool, _browser_actuator)
                _register_basic("browser_operate", _browser_semantic_operation_tool)
    _register_basic_tools(_register_basic, settings)
    # M51: 四段式文件修改（read→match→diff→apply+verify，替代 sed/heredoc 盲替换）
    _register_basic(
        "edit_file",
        EditFileTool(
            artifact_store=_artifact_store,
            file_service=_file_service,
            require_version_precondition=True,
        ),
    )
    # EVO-d5db88d9: 按需读取工具完整 Schema（懒加载配套；零副作用可始终注册）
    from llm_loop.tools.registry import GetToolSchemaTool

    registry.register(GetToolSchemaTool(registry))
    # M18 AA8: 工具内兜底超时读配置值（注册表另有线程级超时兜底）
    # EVO-20261014-7ba73d88: push/publish/全量测试闸提示记录器（机器事实探测 +
    # review_gate_probe 观测事件落盘；观测失败记 unknown，不授予审查资格或免审）。
    def _review_gate_audit(action_type: str, detail_text: str, sid: str) -> None:
        status_provider.record_action(
            "tool.review_gate", action_type, detail_text, session_id=sid
        )

    _review_gate_recorder = make_review_gate_probe(
        event_store, current_session_id.get, _review_gate_audit
    )
    _register_basic(
        "execute_command",
        ExecuteCommandTool(
            timeout_s=_tool_timeout,
            sandbox_mode=settings.tool_runtime.exec_sandbox,
            sandbox_image=settings.tool_runtime.exec_sandbox_image,
            review_gate_recorder=_review_gate_recorder,
            safety_audit_dir=settings.audit_dir,
        ),
    )
    # Task Git is available only after the independent Host authority has
    # been installed. No model-supplied Lease/worktree/Git argv is accepted.
    # The legacy tool surface remains unchanged before Host bootstrap.
    _task_authority_root = _task_runtime._installed_authority_root()
    if _task_authority_root is not None and _task_authority_root.is_dir():
        try:
            (Path(settings.audit_dir) / "git-locks").mkdir(mode=0o700, exist_ok=True)
        except OSError:
            logger.warning("Task Git lock root unavailable; broker will HOLD", exc_info=True)
        _register_basic("task_git_commit", TaskGitCommitTool())
    # P0-A: shared Web/Feishu lifecycle uses a generation-bound dedicated surface.
    _register_service_tools(_register_basic, settings, _review_gate_recorder)
    # EVO-20260814: 后台任务查询/终止（配合 execute_command run_in_background=true）
    _register_basic("job_output", JobOutputTool())
    _register_basic("job_kill", JobKillTool())
    # DSH-PLUGINS-20260816 ③: 文件搜索（glob + 内容 grep，工具优先免碎调用）
    _register_basic("search_files", SearchFilesTool())
    # Convergence signals are telemetry only.  Do not register a meta-router:
    # when the model knows the next concrete action it must call that real tool directly.
    # DSH-PLUGINS-20260816 ②: 定时提醒（at/after/rate → interop notify 注入会话）
    # BUGFIX(2026-08-27 双Store分裂): 注册工具与 SchedulerThread 共享同一
    # ScheduleStore 实例——原 ScheduleTool() 惰性自建与下方 engine.scheduler
    # 装配处 ScheduleStore() 分裂为两个实例，due() 只扫内存互不可见 → 永不触发；
    # 路径从 settings.data_dir 绝对化派生，消除 LFL_DATA_DIR env 与进程 cwd
    # 双基准导致的落点分裂（实证：注册与调度写读不同 schedule.json）。
    _schedule_store = ScheduleStore(
        Path(settings.data_dir).resolve() / "schedule.json"
    )

    def _schedule_goal_binding(session_id: str) -> tuple[str, str] | None:
        """Strict-session active Goal identity for delegated wake lifecycle fencing."""
        return GoalStore(settings.audit_dir).active_identity(session_id)

    _register_basic(
        "schedule",
        ScheduleTool(
            store=_schedule_store,
            goal_binding_resolver=_schedule_goal_binding,
        ),
    )
    _register_basic("schedule_cancel", ScheduleCancelTool(store=_schedule_store))
    _register_basic("schedule_upgrade", ScheduleUpgradeTool(store=_schedule_store))
    # 提权闭环（EVO-20260923-c58a0bb1 accepted）: 申请/等待人工决定（配套
    # execute_command.escalation_token + registry 灾难层令牌校验 + web 弹窗审批）
    _register_basic("escalation_request", EscalationRequestTool(store=_escalation_store))
    _register_basic("escalation_wait", EscalationWaitTool(store=_escalation_store))
    # DESIGN-20261114（Deepin P0）: 沙盒外单文件 read/write 人工授权申请
    # （配套 web 审批端点 host-grant 登录会话强制 + HostCapabilityGrantStore
    # 持久签发 + execute_command host_grant_id 单次消费）
    _register_basic("host_access_request", HostAccessRequestTool(store=_escalation_store))
    _register_basic("web_fetch", WebFetchTool(timeout_s=_tool_timeout))
    # M48: 网络搜索（Bing/百度双后端降级）
    _register_basic("web_search", WebSearchTool(timeout_s=_tool_timeout))

    # P3-1(2026-08-15)/P1-B(2026-10-09): MCP 客户端接入（MCP_SERVERS env；
    # stdio 与 Streamable HTTP 双传输 + 双时代协议协商 + schema 透传 +
    # 五态包装 + 超时/审计复用；单服务器 fail-open）
    # P1-C(2026-10-09): 装配改经 mcp_assembly——安装实例（workspace>user）
    # → legacy MCP_SERVERS 合并优先级；同一精确身份冲突报告不叠加；
    # 装配后记录 catalog epoch 基线（热刷新失效判据）
    try:
        from llm_loop.extensions.store import ExtensionStore  # r9-import-exempt: plugin
        from llm_loop.tools.mcp_assembly import assemble_mcp_tools, default_file_sources

        _mcp_ext_paths = settings._extra.get("runtime_paths")
        if not isinstance(_mcp_ext_paths, RuntimePaths):
            _mcp_ext_paths = resolve_runtime_paths(
                data_dir=settings.data_dir,
                code_root=Path(__file__).resolve().parents[2],
            )
        # P0-1：文件配置层与 skills 同规则——linked release snapshot 运行时
        # 项目级 .mcp.json 从主 worktree（git_common_root）读，否则 code_root。
        _mcp_project_root = _mcp_ext_paths.git_common_root or _mcp_ext_paths.code_root
        _mcp_file_sources = default_file_sources(
            data_dir=_mcp_ext_paths.data_dir,
            project_root=_mcp_project_root,
            mode=settings.mcp_file_config,
        )
        _mcp_tools = assemble_mcp_tools(
            registry,
            ExtensionStore(_mcp_ext_paths.extensions_dir),
            settings.mcp_servers_raw,
            _mcp_file_sources,
        )
        if _mcp_tools:
            logger.info("MCP 工具注册 %d 个: %s", len(_mcp_tools), ", ".join(_mcp_tools[:6]))
    except Exception:  # noqa: BLE001 — MCP 装配失败不影响核心链路
        logger.exception("MCP 工具装配失败（fail-open）")

    # EVO-20260811-f94e5306: 变更通告（修改类工具调用记录，多会话协调）
    def _change_log_hook(call):
        from llm_loop.introspection.proc_version import record_change_log

        if call.name in (
            "execute_command",
            "write_file",
            "edit_file",
            "delete_file",
            "append_file",
        ):
            record_change_log(
                call.name,
                f"arguments={str(call.arguments)[:200]}",
                session_id=str(current_session_id_ctx.get() or ""),
            )

    registry.add_pre_execute_hook(_change_log_hook)

    # P1: 嵌入服务（EMBEDDING_PROVIDER, §3.6）
    embedder = None
    if settings.embedding_provider == "hash":
        embedder = HashEmbedder(dim=settings.embedding_dim)
    elif settings.embedding_provider == "api":
        from llm_loop.memory.embedder import APIEmbedder

        embedder = APIEmbedder(
            api_key=settings.embedding_api_key,
            base_url=settings.embedding_base_url,
            model=settings.embedding_model,
        )
    # none → embedder 保持 None；D7: 检索器壳仍装配（本地 ONNX 重排可用时承接降级分支）

    # P1: 语义检索器（RETRIEVE_*, §3.6）
    semantic_retriever = None
    if embedder is not None:
        # HashEmbedder/SemanticRetriever 均已提升为模块级导入（local_imports 棘轮只减不增）

        # T0-B（2026-09-16）: 主嵌入=api（8765/bge）时注入 hash 回退引擎——
        # 8765 不可用 → 查询/缓存/阈值整套切 hash 空间，绝不混向量空间（见 retriever T0-B）。
        _fallback_embedder = (
            HashEmbedder(dim=settings.embedding_dim)
            if settings.embedding_provider == "api"
            else None
        )
        semantic_retriever = SemanticRetriever(
            embedder,
            timeout_s=settings.retrieve_timeout_s,
            semantic_top_k=settings.retrieve_semantic_top_k,
            memory_dir=settings.memory_dir,
            archive_dir=settings.archive_dir,
            fallback_embedder=_fallback_embedder,
        )
    else:
        # D7 两段式语义检索: EMBEDDING_PROVIDER=none 时仍装配检索器壳——主语义
        # 通道为空，但本地 ONNX 重排器（模型已下载至 LFL_SEMANTIC_MODEL_DIR 或
        # 默认缓存目录时）在 search() 降级分支提供 词法粗筛→cosine 重排；
        # 模型不存在 → semantic_available()=False，各消费方行为与 None 完全一致。
        semantic_retriever = SemanticRetriever(
            None,
            timeout_s=settings.retrieve_timeout_s,
            semantic_top_k=settings.retrieve_semantic_top_k,
            memory_dir=settings.memory_dir,
            archive_dir=settings.archive_dir,
        )


    # Persistent Knowledge path identity.  Production load_settings supplies the
    # exact RuntimePaths object; direct Settings construction in tests/factories is
    # normalized here without making cwd authoritative for mutable state.
    _runtime_paths = settings._extra.get("runtime_paths")
    if not isinstance(_runtime_paths, RuntimePaths):
        _path_env: dict[str, str] = {}
        if settings.experiences_dir not in {"", "./experiences", "experiences"}:
            _path_env["EXPERIENCES_DIR"] = settings.experiences_dir
        if settings.methods_dir not in {"", "./data/methods", "data/methods"}:
            _path_env["METHODS_DIR"] = settings.methods_dir
        if settings.method_seed_dir not in {"", "./methods", "methods"}:
            _path_env["METHOD_SEED_DIR"] = settings.method_seed_dir
        if settings.skills_dir not in {"", "./skills", "skills"}:
            _path_env["SKILLS_DIR"] = settings.skills_dir
        if settings.docs_dir not in {"", "./docs", "docs"}:
            _path_env["DOCS_DIR"] = settings.docs_dir
        _runtime_paths = resolve_runtime_paths(
            data_dir=settings.data_dir,
            code_root=Path(__file__).resolve().parents[2],
            env=_path_env,
            data_dir_explicit=False,
        )

    if semantic_retriever is not None:
        # RuntimePaths is the authority for mutable Method cache placement; do not let
        # cwd decide where semantic Method vectors are persisted.
        semantic_retriever.configure_method_dir(_runtime_paths.methods_dir)
        semantic_retriever.configure_experience_cache_dir(
            _runtime_paths.data_dir / "experience-embeddings"
        )
        # D7-2: 两段式重排向量缓存同归 RuntimePaths 权威目录（(text_sha256,
        # MODEL_ID) 键控，独立于主嵌入缓存文件）
        semantic_retriever.configure_rerank_cache_dir(
            _runtime_paths.data_dir / "semantic-rerank-embeddings"
        )
        if settings.semantic_memory_enabled:
            # Semantic enablement is explicit, so make existing memory hot before this
            # engine can serve its first request. This startup gate is outside the
            # foreground search path; ongoing writes are vectorized asynchronously.
            _memory_warm = semantic_retriever.warm_memory_store(memory)
            logger.info("semantic memory startup warmup: %s", _memory_warm)
            if int(_memory_warm.get("remaining_missing", 0) or 0) > 0:
                logger.warning(
                    "semantic memory startup warmup incomplete: %s", _memory_warm
                )
            def _memory_post_save_hook(entry: Any) -> None:
                # fail-open observer：入队结果（bool）无消费方，显式丢弃以符合 hook 契约
                semantic_retriever.schedule_memory_entry(entry)

            memory.add_post_save_hook(_memory_post_save_hook)
        if settings.semantic_archive_enabled and archive is not None:

            def _archive_post_save_hook(entry: Any) -> None:
                # fail-open observer：同上，丢弃入队结果
                semantic_retriever.schedule_archive_entry(entry)

            archive.add_post_save_hook(_archive_post_save_hook)

    def _knowledge_health_snapshot() -> dict[str, Any]:
        return inspect_knowledge_health(_runtime_paths)

    _engine_ref: dict[str, LoopEngine] = {}

    def _effective_model_binding() -> tuple[Any, str, str, str]:
        """Return registry/model/scope/source for the facts effective at this instant."""
        run_label = str(current_model_label_ctx.get() or "").strip()
        engine_ref = _engine_ref.get("engine")
        if run_label and engine_ref is not None:
            bucket = engine_ref._run_state()
            registry_snapshot = (
                bucket.routing_registry_snapshot if bucket.routing_epoch_active else None
            )
            return registry_snapshot, run_label, "current_run", "run_latched_registry"
        return (
            model_pool.default_registry_snapshot(),
            settings.llm_model,
            "startup_default",
            "startup_registry",
        )

    def _effective_model_status() -> dict[str, Any]:
        registry_snapshot, label, scope, source = _effective_model_binding()
        return assemble_effective_model_status(registry_snapshot, label, scope, source)

    # 架构自省（M17 FR-REVIEW-AI-05: config_status 闭包含演进状态摘要，fail-open;
    # M18 AA10: memory_stats_fn 补记忆真实数据）
    status_provider = ArchitectureStatusProvider(
        audit_dir=settings.audit_dir,
        cooldown_s=settings.status_report_cooldown_s,
        enabled=settings.self_inspection_enabled,
        config_status=_build_config_status_with_evolution(
            settings,
            model_registry_resolved,
            effective_model_status_fn=_effective_model_status,
        ),
        archive_stats_fn=(
            (lambda: {"archived_total": 0})
            if archive is None
            else lambda: _sum_archive_stats(archive)
        ),
        memory_stats_fn=_build_memory_stats_fn(memory),
        # P1-12(2026-08-16): 工作区变更检测——guard 检测 .env/providers.json/src/skills
        # 变化后写 data/workspace_changed.json, AI 经 architecture_status 自查可见
        workspace_changed_fn=lambda: _read_workspace_changed_flag(settings.data_dir),
        # spec 5.3.1/D6: 路由三元组（进程级一次解析，随审计行顺带落盘）
        route_fn=lambda: get_route_context().__dict__,
    )

    status_provider.set_knowledge_health_fn(_knowledge_health_snapshot)
    if settings.local_runtime_observer == "lfrt":
        status_provider.set_local_runtime_fn(make_lfrt_status_fn(settings.lfrt_cli))

    # spec 6.5.4/D6: route.missing 留痕回调接既有审计单口（C-G1 遗留接线，恰一次）
    set_route_audit_fn(status_provider.record_action)

    # M2-G1.1: tool_octet 观测流 sink 一次性接线（沿用 set_route_audit_fn 装配模式；
    # writer 仍为 status_provider._write_audit 单一 SoT；enablement 来自启动期 typed Settings）
    register_octet_sink(
        status_provider.append_audit_line,
        enabled=settings.tool_runtime.tool_octet,
    )

    registry.add_post_result_observer(_make_tool_fault_observer(status_provider))

    # Current-run model-window facts use the same run-latched registry as routing.
    # Outside a run, report the startup default registry explicitly as startup scope.
    def _model_window_snapshot() -> dict:
        registry_snapshot, label, scope, source = _effective_model_binding()
        if registry_snapshot is None:
            return {
                "label": label,
                "context": None,
                "scope": scope,
                "source": "run_registry_unavailable" if scope == "current_run" else source,
            }
        try:
            pid, mid = registry_snapshot.resolve(label)
            spec = registry_snapshot.providers[pid].models.get(mid)
            return {
                "label": f"{pid}/{mid}",
                "context": spec.context if spec else None,
                "scope": scope,
                "source": source,
            }
        except Exception:  # noqa: BLE001 — lookup failure stays unknown, never borrowed
            return {"label": label, "context": None, "scope": scope, "source": source}

    status_provider.set_model_context_fn(_model_window_snapshot)

    # 修正/检索工具注册表（M12 T50: RuntimeParams 与 ctx.strategy 共享 dict 引用）
    from llm_loop.core.runtime_params import RuntimeParams

    correction_ctx = CorrectionContext()
    correction_ctx.task_evidence_verifier = task_evidence_verifier
    runtime = RuntimeParams(settings, strategy=correction_ctx.strategy)
    runtime.set_persist_path(settings.audit_dir / "param_adjust_history.jsonl")
    runtime.set_max_adjust_per_round(settings.param_adjust_per_round)
    correction_ctx.runtime = runtime  # T50: adjust_strategy 消费/计数经 runtime
    # M57 配置面收敛: architecture_status 展示 adjust_strategy 当前生效值（AI 可查可验证）
    status_provider.set_runtime_params_fn(lambda: runtime.current())
    # M59 配置面收敛: 语义检索召回上限接 runtime（AI 经 adjust_strategy 可调）
    if semantic_retriever is not None:
        semantic_retriever.set_top_k_provider(lambda: runtime.retrieve_semantic_top_k)
    corrections = CorrectionToolRegistry(
        correction_ctx,
        audit_dir=settings.audit_dir,
        status_provider=status_provider,
        archive_store=archive,  # T22: search_archive
        lane_lock_strict=settings.lane_lock_strict,
        lane_enforce_cross_goal=settings.lane_enforce_cross_goal,
        lane_repo_root=settings.lane_repo_root,  # M2-A（P1-A）: 宿主配置接线
    )
    correction_ctx.retry_executor = lambda name, args: registry.execute(_make_tool_call(name, args))
    # M50（design §5.6）: refresh_config 扩展 — 重载 env 同时重读 data/providers.json，重建注册表
    # 失败保持旧 registry + 如实标注 (DFX-REL-08 fail-open)
    # 实现提取至 introspection/providers_registry_reload.py 以便于独立测试
    from llm_loop.introspection.providers_registry_reload import install_refresh_executor

    # 临时初始化为占位 (factory 尚未构造 engine 上下文, install 时机选在 LoopEngine 构造后)
    correction_ctx.refresh_executor = lambda: "配置重载执行器待 install (M50)"

    # M12 T52: 演进建议存储装配
    from llm_loop.introspection.evolution import EvolutionStore

    correction_ctx.evolution_store = (
        EvolutionStore(settings.audit_dir) if settings.evolve_enabled else None
    )
    correction_ctx.evolve_local_exec = settings.evolve_local_exec
    correction_ctx.evolve_exec_whitelist = settings.evolve_exec_whitelist
    # M16 审计（FR-AUDIT-AI-01/05/06）: 验证/回滚经 RULE-AI-06 移交 AI（程序不代验证/回滚），
    # 不装配 EvolutionVerifier/ExecutionRollback（模块已删除）
    # M12 深化 T64: 自我评估器装配（EVAL-01/04，数据源复用 status + audit JSONL）
    from llm_loop.introspection.evaluator import SelfEvaluator

    correction_ctx.evaluator = SelfEvaluator(
        status_provider=status_provider,
        audit_dir=settings.audit_dir,
        min_samples=getattr(settings, "self_eval_min_samples", 5),
        span=getattr(settings, "self_eval_span", 50),
        # EVO-20260816-f1f73a0d: 采样时间窗 24h（防历史异常污染当前评估）
        window_hours=24.0,
    )
    # M48/P6（design §5.3）: 模型路由池注入；会话 getter/setter 由 exact
    # session_binding_resolver 或显式 control-plane Session 局部绑定，不存放 shared callback。
    # 此处只注入 pool 让 tool_defs() 完整（让 LLM 在工具列表中看到 model_catalog/switch_model）。
    correction_ctx.model_pool = model_pool

    # T23: 统一检索实现注入（search_records）+ T31 语义路径
    # P1-2: 经验库装配（fail-open，目录不存在时检索如实返回未命中）
    from llm_loop.experiences.store import ExperienceStore

    def _knowledge_write_guard() -> bool:
        return bool(_knowledge_health_snapshot().get("writes_enabled"))

    experience_store = ExperienceStore(
        _runtime_paths.experiences_dir,
        semantic_ranker=(
            semantic_retriever.rank_cached_candidates
            if semantic_retriever is not None and settings.semantic_experience_enabled
            else None
        ),
        write_guard=_knowledge_write_guard,
    )  # semantic experience is independently qualified
    if semantic_retriever is not None and settings.semantic_experience_enabled:
        _experience_warm = semantic_retriever.warm_experience_store(experience_store)
        logger.info("semantic experience startup warmup: %s", _experience_warm)
        if int(_experience_warm.get("remaining_missing", 0) or 0) > 0:
            logger.warning(
                "semantic experience startup warmup incomplete: %s", _experience_warm
            )
        experience_store.add_post_save_hook(
            semantic_retriever.schedule_experience_candidate
        )
    method_store = MethodStore(
        _runtime_paths.methods_dir,
        seed_dir=_runtime_paths.method_seed_dir,
        write_guard=_knowledge_write_guard,
    )
    if semantic_retriever is not None and settings.semantic_method_enabled:
        _method_warm = semantic_retriever.warm_method_store(method_store)
        logger.info("semantic method startup warmup: %s", _method_warm)
        if int(_method_warm.get("warmup_remaining_missing", 0) or 0) > 0:
            logger.warning(
                "semantic method startup warmup incomplete within its bounded candidate slice: %s",
                _method_warm,
            )
        elif int(_method_warm.get("deferred_missing", 0) or 0) > 0:
            logger.info(
                "semantic method startup warmup deferred %d candidates by its bounded budget; "
                "keyword recall remains available and vectors warm incrementally",
                int(_method_warm.get("deferred_candidates", 0) or 0),
            )
        def _method_post_save_hook(record: Any) -> None:
            # fail-open observer：丢弃入队结果（bool），符合 hook 契约
            semantic_retriever.schedule_method_candidate(
                method_store.semantic_candidate(record)
            )

        method_store.add_post_save_hook(_method_post_save_hook)
    # REPORT-20260924 多查询融合影子模式：mode=shadow 时旁路测量（延迟/排序差异 JSONL），主路径零行为
    multiquery_probe = None
    if (
        settings.semantic_memory_enabled
        and settings.retrieval_multiquery_mode == "shadow"
        and semantic_retriever is not None
    ):
        multiquery_probe = MultiqueryShadowProbe(
            rewriter=make_llm_rewriter(llm),
            out_path=Path(settings.data_dir) / "retrieval_shadow.jsonl",
        )
    # TASK-ac085ab1-002/003: 精确水合打点 sink + 规则反馈注释投影（均 fail-open，
    # 复用既有 EventStore 与 event_logs_dir，不新建账本）。
    # 显式标注默认 None 的回调槽位；启用分支内用独立函数名装配再回填，
    # 避免同槽位 def 重声明遮蔽（pyright 视 def 为符号声明）。运行时语义不变。
    _knowledge_read_sink: Callable[[dict], None] | None = None
    _rule_feedback_projection = None
    if getattr(event_store, "enabled", False):
        def _append_knowledge_read_event(payload: dict) -> None:
            sid = str(payload.get("session_id") or "")
            if not sid:
                return  # 无法归属会话：不打点（fail-open，不阻断检索）
            event_store.append(sid, KNOWLEDGE_READ_EVENT_TYPE, payload)

        _knowledge_read_sink = _append_knowledge_read_event
        _rule_feedback_projection = RuleFeedbackProjection(settings.event_logs_dir)
    searcher = RecordSearcher(
        audit_dir=settings.audit_dir,
        memory_store=memory,
        archive_store=archive,
        episode_store=episode_store,
        experience_store=experience_store,  # P1-2: 经验库检索接入
        method_store=method_store,
        semantic_retriever=semantic_retriever,  # T31: 语义召回
        semantic_memory_enabled=settings.semantic_memory_enabled,
        semantic_archive_enabled=settings.semantic_archive_enabled,
        semantic_method_enabled=settings.semantic_method_enabled,
        file_effect_query=_file_effect_query,
        synopsis_store=_synopsis_store,
        synopsis_source_resolver=_resolve_synopsis_source,
        multiquery_shadow=multiquery_probe,
        knowledge_read_sink=_knowledge_read_sink,
        rule_feedback_projection=_rule_feedback_projection,
    )

    # TASK-ac085ab1-004: 受限结算通道装配——build_pending_settlement /
    # submit_settlement_batch 接到模型工具面（settlement_pending /
    # settlement_submit，经 registry_experience 注册）。EventStore 未启用时
    # 不装配 → 两工具回执"通道不可用"（零行为，不伪造清单、不落账）；
    # rule_lookup 复用检索器同一 RuleIndex 真值源（存在性判断，不走 search
    # 主路径，不触发 knowledge_read 打点）。
    correction_ctx.settlement = (
        SettlementChannel(
            event_store=event_store,
            method_store=method_store,
            experience_store=experience_store,
            rule_lookup=searcher.rule_exists,
            # P-SET-7（GOAL-20261016-cf563b27 批次一）：EventStore 同源事件目录
            # ——确定任务 slot 的规则回执跨会话查重/抵扣经该目录投影扫描。
            event_logs_dir=settings.event_logs_dir,
        )
        if getattr(event_store, "enabled", False)
        else None
    )

    # EVO-20260814: 适配器同时支持 search_records（可调用）与 event_stream（对象方法）
    class _RecordSearcherAdapter:
        """可调用 + 方法双接口（search 走调用，event_stream 走方法）."""

        def __init__(self, searcher: Any) -> None:
            self._searcher = searcher

        def __call__(self, **kw: Any) -> list[dict]:
            return self._searcher.search(**kw)

        def event_stream(self, **kw: Any) -> list[dict]:
            return self._searcher.event_stream(**kw)

        def hydrate_episode(self, **kw: Any) -> dict | None:
            return self._searcher.hydrate_episode(**kw)

        @property
        def last_diagnostics(self) -> Any:
            """R3(P0-3): experience 检索诊断透传（工具层 duck-typing 读取；缺失 None）."""

            return getattr(self._searcher, "last_diagnostics", None)

        @property
        def semantic_diagnostics(self) -> Any:
            """最近一次 semantic 检索的机械诊断，供运行态观测/评测读取."""

            return getattr(self._searcher, "semantic_diagnostics", None)

    corrections._search_records_fn = _RecordSearcherAdapter(searcher)  # noqa: SLF001
    corrections._experience_store = experience_store  # noqa: SLF001 — P1-2: 工具分派注入
    corrections._method_store = method_store  # noqa: SLF001 — Method lifecycle/tool actions

    # P2-3: docs/ 文档语义检索装配（fail-open，不阻断启动）
    try:
        docs_searcher = DocsSearcher(
            docs_dir=str(_runtime_paths.docs_dir),
            semantic_retriever=(
                semantic_retriever if settings.semantic_docs_enabled else None
            ),
        )

        class _DocsSearcherAdapter:
            """A4: 包装 DocsSearcher（search + recent_docs 通道，供 search_docs 未命中引导）."""

            def __init__(self, searcher: DocsSearcher) -> None:
                self._searcher = searcher

            def __call__(self, **kw: Any) -> list[dict]:
                return self._searcher.search(**kw)

            def recent_docs(self, limit: int = 5) -> list[dict]:
                return self._searcher.recent_docs(limit=limit)

        corrections._search_docs_fn = _DocsSearcherAdapter(docs_searcher)  # noqa: SLF001
    except Exception:  # noqa: BLE001 — 装配失败不阻断启动
        logger.warning(
            "docs/ 检索装配失败（fail-open），search_docs 将回执'检索不可用'", exc_info=True
        )

    # P2-2: fail-open 数据丢失恢复通道装配
    from llm_loop.recovery.channel import RecoveryChannel

    def _recovery_action_trace(action_type: str, detail: str) -> None:
        with suppress(Exception):
            status_provider.record_action("recovery", action_type, detail)

    recovery_channel = RecoveryChannel(
        backup_store=backup_store,
        action_trace_fn=_recovery_action_trace,
    )
    # 启动时清理超期超量备份（fail-open，不影响启动）
    try:
        cleanup_result = backup_store.cleanup()
        if cleanup_result.get("pruned", 0) > 0:
            logger.info("恢复备份 GC: 清理 %s 份过期/超量备份", cleanup_result["pruned"])
    except Exception:  # noqa: BLE001 — GC 失败不影响启动
        logger.warning("恢复备份 GC 启动清理失败（fail-open）", exc_info=True)
    corrections._recovery_channel = recovery_channel  # noqa: SLF001 — P2-2: 工具分派注入
    corrections._recovery_sessions_dir = settings.sessions_dir  # noqa: SLF001 — 兼容fallback
    corrections._recovery_sessions_dir_fn = lambda: session_store.root  # noqa: SLF001 — workspace动态根
    corrections._recovery_session_store = session_store  # noqa: SLF001 — 复用全局sid归属/原子恢复
    corrections._recovery_memory_dir = settings.memory_dir  # noqa: SLF001
    corrections._skills_dir = str(_runtime_paths.skills_dir) or None  # noqa: SLF001 — B3: 插件化 Skill 目录注入
    # P1-A（DESIGN-20261009 §5.3/§5.4）: 扩展 store/catalog 装配（fail-open 零回归）
    try:
        from llm_loop.extensions.catalog import ExtensionCatalog  # r9-import-exempt: plugin
        from llm_loop.extensions.store import ExtensionStore  # r9-import-exempt: plugin

        corrections._extensions_catalog = ExtensionCatalog(  # noqa: SLF001 — 工具分派注入
            ExtensionStore(_runtime_paths.extensions_dir)
        )
    except Exception:  # noqa: BLE001 — 装配失败降级为无扩展目录（skill_list/load 仍可用）
        logger.warning("扩展 store/catalog 装配失败（fail-open）", exc_info=True)
    corrections._skill_execution_facts = {  # noqa: SLF001 — 当前执行环境机械事实
        "code_root": str(_runtime_paths.code_root),
        "runtime_root": str(
            Path(settings._extra.get("runtime_root") or _runtime_paths.state_root)
            .expanduser()
            .resolve()
        ),
        # Preserve the logical venv executable path.  ``resolve()`` would follow
        # the venv symlink into the base/uv interpreter and falsely imply that
        # project-installed packages are unavailable.
        "python_executable": str(Path(sys.executable).expanduser().absolute()),
        # Repository-relative paths inside SKILL.md (for example
        # ``scripts/md2pdf.py``) are relative to the code root, not the Skill
        # directory.  This is a path-resolution fact, not an execution strategy.
        "relative_path_base": str(_runtime_paths.code_root),
    }
    status_provider.set_recovery_status_fn(backup_store.status_summary)

    # 自省/修正/检索工具注册进 ToolRegistry（LLM 可见）
    # EVO-20260814 P1-A: RUN_MODE=minimal 时过滤外围工具（飞书出站/playwright/record_skill）
    _corr_hidden = set(_run_mode_hidden(_run_mode))
    if settings.evidence_mode == "enforce":
        _corr_hidden.add("search_archive")
    for td in corrections.tool_defs():
        if td["name"] in _corr_hidden:
            continue
        registry.register(
            _CorrectionAdapterTool(
                corrections,
                name=td["name"],
                description=td["description"],
                parameters=td["parameters"],
                compact_description=td.get("compact_description"),
            )
        )

    # 架构自省：动作轨迹采集挂钩到工具执行前
    registry.add_pre_execute_hook(
        lambda call: status_provider.record_action("action.tool_loop", "tool_call", f"{call.name}")
    )

    # P1: 声明-回执语义匹配（VALIDATE_SEMANTIC=1 时注入，默认关 → P0 行为）
    semantic_matcher: Callable[[str, str], float] | None = None
    if settings.validate_semantic and embedder is not None:
        from llm_loop.memory.embedder import cosine_similarity

        def _semantic_matcher_fn(a: str, b: str) -> float:
            va = embedder.embed(a)
            vb = embedder.embed(b)
            if va is None or vb is None:
                return 0.0
            return cosine_similarity(va, vb)

        semantic_matcher = _semantic_matcher_fn

    validator = DeclarationValidator(
        audit_dir=settings.audit_dir,
        semantic_matcher=semantic_matcher,
        semantic_threshold=settings.validate_semantic_threshold,
        recent_window=settings.validate_recent_window,  # EVO-20260917-27cd77ed C: VALIDATE_RECENT_WINDOW
    )

    # P1: LLM 摘要器（SUMMARY_MODE，§3.6）
    # R6: SUMMARY_MODEL 指定独立摘要模型（成本隔离）；未配置/构造失败 → 回退主模型（fail-open）
    summarizer = None
    if settings.summary_mode in {"sync", "async"}:
        from llm_loop.memory.summarize import Summarizer

        summary_client = llm
        if settings.summary_model:
            try:
                summary_client = model_pool.get_client(settings.summary_model)
            except Exception as exc:  # noqa: BLE001 — 独立摘要模型不可用如实 warning + 回退主模型
                logger.warning(
                    "独立摘要模型 %s 不可用，回退主模型（fail-open）: %s",
                    settings.summary_model,
                    exc,
                )
                summary_client = llm

        summarizer = Summarizer(
            llm_client=summary_client,
            mode=settings.summary_mode,
            timeout_s=settings.summary_timeout_s,
            max_input_chars=settings.summary_max_input_chars,
        )

    # R2: search_archive(with_summary=true) 时生成 LLM 语义摘要
    correction_ctx.summarizer = summarizer

    # P1: 独立记忆提取器（EXTRACT_*, §3.6）
    extractor = None
    if settings.extract_enabled:
        from llm_loop.memory.extractor import MemoryExtractor

        extractor = MemoryExtractor(
            llm_client=llm,
            memory=memory,
            session_store=session_store,
            enabled=True,
            interval_msgs=settings.extract_interval_msgs,
            cooldown_s=settings.extract_cooldown_s,
            max_input_chars=settings.extract_max_input_chars,
            timeout_s=settings.extract_timeout_s,
            audit_dir=settings.audit_dir,
        )

    engine = LoopEngine(
        llm_client=llm,
        registry=registry,
        memory=memory,
        session=session_store,
        settings=settings,
        validator=validator,
        status_provider=status_provider,
        correction_registry=corrections,
        correction_ctx=correction_ctx,
        archive=archive,  # T22: 压缩档案（history sink）
        summarizer=summarizer,  # T28: LLM 摘要
        extractor=extractor,  # T33: 独立记忆提取
        semantic_retriever=semantic_retriever,  # M11 T45: 语义接线
        runtime=runtime,  # M12 T50: 动态参数视图
        fault_classifier=_build_fault_classifier(),
        selfheal_budget=_build_selfheal_budget(settings),
        loop_signal_detector=_build_loop_signal_detector(settings.data_dir),
        llm_pool=model_pool,  # M48（design §5.3）: 会话级模型路由
        recovery=recovery_channel,  # P2-2: fail-open 写失败恢复通道
        event_store=_build_event_store(settings),  # D1: 事件源化（共享同一实例）
        episode_store=episode_store,  # R8.5: resolved episode durable retrieval
        # V12-P0-529-D3: 过载耗尽交接账本由拥有它的 web/queue 入口传入；None=未绑定
        # （耗尽点 fail-closed，如实 llm_error，不伪造 claim）。
        overload_handoff_queue=overload_handoff_queue,
    )

    _engine_ref["engine"] = engine

    engine.file_effect_query = _file_effect_query
    engine.human_file_operations = _human_file_operations

    if _legacy_evidence_migrate_workspace_fn is not None:
        engine._evidence_legacy_migrate_workspace_fn = _legacy_evidence_migrate_workspace_fn

    # M50（design §5.6）: 注入增强版 refresh_config executor — 重读 providers.json
    install_refresh_executor(engine)

    # Learning Plane（design §5.3）职责拆分：所有 task runtime 仅挂 durable journal
    # 作为 producer；只有独立 learning runtime 启动 Reflection consumer。
    # 这恢复 Architecture SoT 的 Task/Learning 运行时分离，避免 Web + Feishu 对共享
    # journal 双消费、双发 provider 请求。
    engine.learning_plane = None
    foreground_probe = ForegroundActivityProbe(engine, settings.sessions_dir)
    foreground_active = foreground_probe.active
    learning_model_resolver = model_pool.get_client
    learning_model_ref = str(settings.learning_model or "").strip()
    learning_resource_target: tuple[str, str] | None = None
    if runtime_role == "learning":
        # A grant uses the startup route until Learning reloads. The probe and
        # worker share the same instance even if refresh replaces the pool cache.
        pinned_client = None
        if settings.learning_independent_cloud_hosts and learning_model_ref:
            try:
                pinned_client = model_pool.get_client(learning_model_ref)
                learning_resource_target = model_pool.registry.resolve(learning_model_ref)
            except Exception:  # noqa: BLE001 - invalid grant preserves the dynamic, yielding route
                pinned_client = None
                learning_resource_target = None
                logger.warning("Learning cloud route unavailable; preserving foreground yield")
        if pinned_client is not None:
            def _resolve_pinned_learning_model(_model_ref: str) -> Any:
                return pinned_client

            learning_model_resolver = _resolve_pinned_learning_model

        def _learning_clients() -> list[object]:
            if pinned_client is None:
                return []  # unknown per-job target retains whole-run yield
            clients: list[object] = [pinned_client]
            if extractor is not None:
                clients.append(extractor.llm)
            return clients

        learning_foreground_probe = LearningForegroundActivityProbe(
            foreground_probe=foreground_active,
            independent_cloud_hosts=settings.learning_independent_cloud_hosts,
            clients=_learning_clients,
        )
        foreground_active = learning_foreground_probe.active
    resource_governor = ResourceGovernor(foreground_probe=foreground_active)
    engine.resource_governor = resource_governor
    lfrt_admission_runtime = (
        LFRTAdmissionRuntimeAdapter(settings.lfrt_cli)
        if settings.local_runtime_admission_authority == "lfrt"
        else None
    )
    provider_call_coordinator = ProviderCallCoordinator(
        resource_governor,
        local_runtime=LocalRuntimeConcurrencyAdapter(),
        settlement_journal=provider_call_settlement_journal,
        admission_authority=settings.local_runtime_admission_authority,
        lfrt_runtime=lfrt_admission_runtime,
    )
    engine.provider_call_coordinator = provider_call_coordinator
    engine.provider_call_settlement_journal = provider_call_settlement_journal
    engine.provider_settlement_projection_index = provider_settlement_projection_index
    # RG-3C shadow accounting reaches auxiliary provider users without changing
    # their scheduling/admission behavior in this phase.
    if summarizer is not None:
        summarizer.provider_call_coordinator = provider_call_coordinator
    if extractor is not None:
        extractor.provider_call_coordinator = provider_call_coordinator
    if settings.learning_plane_enabled:
        learning_journal = LearningJournal(
            path=Path(settings.sessions_dir) / "learning" / "journal.jsonl",
            candidate_lookup=method_store.find_by_evidence,
        )
        engine.learning_journal = learning_journal
        # P0-C: MemoryExtractor interval 调度迁入 Learning Plane——journal 是唯一
        # durable 调度路径，LearningPlane 是唯一消费者；extractor 不再自建线程。
        if extractor is not None:
            extractor.learning_journal = learning_journal
            extractor.model_ref = settings.llm_model or ""
        if runtime_role == "learning":
            # 2026-09-23：工作区激活必须在 plane 消费线程 start() 之前——
            # 积压任务会在毫秒级被受理，若此时 session 根仍平铺（owner ".")，
            # 冲突失败还会把坏 pin 焊进进程内存（本次实战实证：首版激活放在
            # return 前仍冲突）。与 task 公共路径同一函数。
            _activate_default_workspace(engine, settings, workspace_root=workspace_root)

            def _resolve_learning_resource_target(model_ref: str) -> tuple[str, str]:
                if learning_resource_target is not None and model_ref == learning_model_ref:
                    return learning_resource_target
                return model_pool.registry.resolve(model_ref or settings.llm_model)

            def _learning_method_discovery(
                query: str, limit: int
            ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
                # Learning and foreground tasks share the same discoverable pool.
                # Embeddings are an optional recall enhancement, never a prerequisite
                # for reusing an existing candidate.
                lexical = method_store.list(str(query or ""), max(limit * 4, 20))
                if (
                    not settings.semantic_method_enabled
                    or semantic_retriever is None
                    or not semantic_retriever.semantic_available()
                ):
                    return lexical[:limit], {
                        "scope": "method",
                        "semantic_requested": settings.semantic_method_enabled,
                        "semantic_effective": False,
                        "semantic_fallback_reason": (
                            "disabled" if not settings.semantic_method_enabled else "unavailable"
                        ),
                        "semantic_hit_count": 0,
                        "keyword_hit_count": len(lexical),
                        "fused_hit_count": min(len(lexical), limit),
                    }
                result = semantic_retriever.search(
                    query,
                    top_k=limit,
                    scope="method",
                    method=method_store,
                    keyword_results=lexical,
                )
                rows: list[dict[str, Any]] = []
                failures = 0
                for hit in result.entries:
                    ref = str(hit.get("key") or "")
                    record = method_store.get(ref)
                    if record is None:
                        failures += 1
                        continue
                    if record.status == "retired":
                        continue
                    card = record.card()
                    if record.freshness_refs:
                        card["freshness"] = method_store.freshness(record.method_ref)
                    rows.append(card)
                    if len(rows) >= limit:
                        break
                diag = dict(result.diagnostics or {})
                diag["scope"] = "method"
                diag["canonical_hydration_failures"] = failures
                diag["eligible_method_count"] = len(method_store.semantic_candidates())
                return rows, diag

            learning_plane = LearningPlane(
                journal=learning_journal,
                episode_store=episode_store,
                method_store=method_store,
                engine=engine,
                model_resolver=learning_model_resolver,
                resource_governor=resource_governor,
                resource_target_resolver=_resolve_learning_resource_target,
                provider_call_coordinator=provider_call_coordinator,
                memory_extractor=extractor,
                method_discovery=_learning_method_discovery,
                restart_admission_blocked=lambda: task_admission_barrier(
                    Path(settings.data_dir).expanduser(), "learning_job"
                ),
                admission_heartbeat_path=(
                    Path(settings.data_dir).expanduser()
                    / "runtime"
                    / "learning_admission.json"
                ),
                # 2026-09-23 学习通道模型隔离（LFL_LEARNING_MODEL → Settings.
                # learning_model）：学习提取/反思走独立模型（如 flash），
                # 缺省回落会话 source_model（行为不变）。
                model_override=learning_model_ref,
            )
            learning_plane.start()
            engine.learning_plane = learning_plane
            logger.info("Learning Plane dedicated consumer 已启动 journal=%s", learning_journal._path)
        else:
            logger.info("Learning journal producer 已挂载；task runtime 不启动 Reflection consumer")
    else:
        logger.debug("Learning Plane 未启用（LEARNING_PLANE_ENABLED）")

    # Dedicated Learning runtime has no user ingress and must not duplicate the Task
    # plane's BackgroundRunner / Scheduler / Inbox watcher. Everything Reflection needs
    # has already been assembled above, so stop assembly at the plane boundary.
    if runtime_role == "learning":
        return engine

    # EVO 后台 run 改造（对齐 DSH 后台任务）：装配后台 run 执行器——SSE 端点改订阅，
    # run 在后台 daemon 线程执行，断连只停订阅、结果落盘；RUNNER_BACKGROUND=0 回退旧直驱
    from llm_loop.core.loop.runner import BackgroundRunner

    background_runner = BackgroundRunner(engine, enabled=settings.runner_background)
    engine.runner = background_runner
    logger.info("后台 run 执行器已装配 enabled=%s", settings.runner_background)

    # 调度提醒线程：到点写 interop；R8.12/R8.13 后仅进入 interop UI/action，
    # 不再自动回显给 LLM 或触发模型 run。
    # BUGFIX(2026-08-27): 复用上方工具注册处的 _schedule_store（原此处再建
    # 新实例，双 Store 内存互不可见 → 提醒永不触发）
    try:
        from llm_loop.core.scheduler import (
            SchedulerThread,
            rearm_wake_grants,
        )
        from llm_loop.tools.builtin.job_registry import format_session_jobs_facts

        _deliver_schedule = ScheduleWakeDelivery(
            _schedule_store,
            background_runner,
            data_dir=settings.data_dir,
            record_action=engine._record_action,
            goal_binding_resolver=_schedule_goal_binding,
            restart_barrier=lambda: task_admission_barrier(
                Path(settings.data_dir).expanduser(), "web_schedule_wake"
            ),
            jobs_facts=format_session_jobs_facts,
            subject_facts=lambda entry: _render_subject_refs_facts(entry, settings.data_dir),
            # 常驻授权每次触发开新会话执行（设计 §5.3）：新会话不占原会话 run 槽。
            new_session=lambda: session_store.create(),
            # R7：授权时钉死的工作目录与运行时不符 → 降级为通知，不在新目录执行。
            workspace_root=str(Path(workspace_root).resolve()) if workspace_root else str(Path.cwd()),
        )

        engine.scheduler = SchedulerThread(_schedule_store, notify=_deliver_schedule)
        engine.scheduler.start()

        def _rearm_wake_grants(session_id: str, ingress: object) -> None:
            """真人 run 启动钩子（lifecycle 在 run_stream 中调用）：重铸本会话丢失的 wake grant。"""
            rearm_wake_grants(
                _schedule_store,
                session_id,
                ingress,
                goal_binding_resolver=_schedule_goal_binding,
            )

        engine.rearm_wake_grants = _rearm_wake_grants
    except Exception:  # noqa: BLE001 — 调度装配失败不影响核心链路
        logger.exception("调度提醒线程装配失败（fail-open）")
        engine.scheduler = None

    # 协调 inbox 主动感知：新 pending 只进入 interop UI/action observability。
    # R8.13/E26 禁止把未绑定外部消息归因到“最近会话”，也禁止 watcher 伪造
    # user_text 自动启动模型。未来由输入侧显式“接受/插入”动作完成用户授权。
    try:
        from llm_loop.core.interop_watch import InboxWatcher

        def _on_inbox_notify(names: Sequence[str]) -> None:
            """Record inbox state without guessing a target conversation."""
            try:
                engine._record_action(
                    "interop.pending_notify",
                    "awaiting_user_authorization",
                    f"count={len(names)};files={', '.join(names)};prompt_chars=0",
                )
            except Exception:  # noqa: BLE001 — observability failure must not block watcher
                logger.warning("interop.pending_notify 审计写入失败（fail-open）")

        def _inbox_wakeup(names: Sequence[str]) -> None:
            """Legacy INBOX_WAKEUP callback: intentionally no model run after R8.13."""
            try:
                engine._record_action(
                    "interop.coordinate_wakeup",
                    "blocked_no_user_authorization",
                    f"files={', '.join(names)};prompt_chars=0",
                )
            except Exception:  # noqa: BLE001 — observability only
                logger.warning("interop.coordinate_wakeup 审计写入失败（fail-open）")

        engine.inbox_watcher = InboxWatcher(
            inbox_dir=Path(settings.data_dir) / "interop" / "lfl_to_dsh" / "pending",
            on_notify=_on_inbox_notify,
            wakeup_fn=_inbox_wakeup,
        )
        engine.inbox_watcher.start()
    except Exception:  # noqa: BLE001 — 监视装配失败不影响核心链路
        logger.exception("协调 inbox 监视装配失败（fail-open）")
        engine.inbox_watcher = None

    # 工作区管理（对齐 DSH Workspace）：与 learning 分支共用同一激活函数
    # （2026-09-23 提取；原内联块语义不变）。
    _activate_default_workspace(engine, settings, workspace_root=workspace_root)

    # R1: 上下文占用分解注入 architecture_status（AI 每轮可见，自主决策压缩/切换）
    status_provider.set_context_breakdown_fn(lambda: engine._run_state().last_breakdown)
    # EVO-20260827-ed4c1350（P0-B）: 有效预算归因（engine 每 round 刷新 last_budget_info）
    status_provider.set_budget_fn(lambda: engine._run_state().last_budget_info)
    # 2026-09-04 P1: 最近一次真实 provider request 的 context/cache 事实按需可查，
    # 不再靠 prompt 注入让模型猜 headroom / prefix 漂移。
    status_provider.set_request_usage_fn(
        lambda: engine._run_state().last_request_usage
    )
    status_provider.set_causality_fn(
        lambda sid: diagnose_event_store(engine._event_store, sid)
    )
    # EVO-20260818（spec §5.4.1-2）: cache_health/cache_guard 对外可观测注入——
    # cache_guard 回调透传 session_id（guard 窗口 per-session，grill-me Q11）；fail-open
    try:
        llm.ensure_guard()  # 预创建 guard——快照进程启动即可用（懒创建会让端点首请求前无数据）

        def _cache_health_with_window() -> dict | None:
            """cache_health 快照 + 缓存窗口镜像（2026-08-24: cache.window 可观测）."""
            snap = engine._cache_monitor.snapshot()
            if snap is None:
                return None
            win = getattr(engine._run_state(), "last_cache_window", None)
            if win is None:
                return snap
            snap = dict(snap)
            snap["window"] = {
                "summary": win.summary(),
                "cached_tokens": win.cached_tokens,
                "prompt_tokens": win.prompt_tokens,
                "hit_ratio": round(win.hit_ratio, 4),
                "boundary_chars": win.boundary_chars,
                "boundary_msg_index": win.boundary_msg_index,
                "boundary_mapping": "estimated_message_chars",
                "boundary_exact": bool(getattr(win, "boundary_exact", False)),
                "stable_prefix_fp": engine._run_state().last_cache_window_stable_fp,
                "cache_prefix_epoch": engine._run_state().cache_prefix_epoch,
                "compaction_epoch": engine._run_state().compact_event_seq,
                "cached_msgs": win.cached_msgs[-8:],  # 展示截断（完整见事件日志）
                "new_msgs": win.new_msgs[-8:],
            }
            return snap

        status_provider.set_cache_health_fn(_cache_health_with_window)
        status_provider.set_cache_guard_fn(
            lambda sid: llm.guard.snapshot(session_id=sid) if llm.guard is not None else None
        )
    except Exception:  # noqa: BLE001 — 注入失败 fail-open（字段 None，不影响 engine）
        logger.warning("cache_health/cache_guard 可观测注入失败（fail-open）")

    # T3: 上下文占用率注入 runtime（memory_top_k 自适应消费；breakdown 不可用时走默认值零回归）
    def _context_usage_ratio() -> float:
        bd = engine._run_state().last_breakdown
        if bd is None:
            return 0.0
        total = getattr(bd, "total_chars", 0) or 0
        cap = getattr(bd, "max_chars", 0) or 0
        return total / cap if cap > 0 else 0.0

    runtime.set_context_usage_fn(_context_usage_ratio)
    # T4（spec.md 5.3.1）: 待办聚合注入 architecture_status（AI 一站式感知系统待办）
    status_provider.set_pending_actions_fn(_build_pending_actions_fn(settings))

    # 子代理继承父工具执行域；不因 child 身份维护第二套静态工具能力表。
    # 轮数默认跟随 operator/main resource budget；有限 recursion depth 仍是并发资源边界。
    def _subagent_parent_session(parent_sid: str):
        # spawn_subagent runs inside the parent's live run. Until the normal run save,
        # the in-memory Session is the current mechanical source of truth.
        with engine._run_state_mgr.guard:
            return engine._run_sessions.get(parent_sid)

    # fleet slice 4 (G1): 显式 opt-in 才构造 ProjectCoordinator；缺省（fleet_workspace_root
    # 为空）保持 None → 全部 fleet 行为关闭（lease/心跳/结算/subagent_lease 工具事实面维持
    # 既有 fail-closed 现状，零回归）。owner_id 每进程唯一：重启即新协调者身份，
    # 跨代接管走盘上 CAS reclaim，程序不做 liveness 判断。
    _fleet_coordinator: ProjectCoordinator | None = None
    if settings.fleet_workspace_root:
        _fleet_coordinator = ProjectCoordinator(
            fleet_dir=settings.fleet_state_dir
            or str(Path(settings.data_dir) / "fleet"),
            project_id=settings.fleet_project_id or "default",
            physical_root=settings.fleet_workspace_root,
            repo_head=settings.fleet_repo_head,
            owner_id=uuid.uuid4().hex,
        )
    def _child_context_limits(model_ref: str) -> tuple[int, int | None, float] | None:
        """Snapshot model/provider capacity from the same live registry as the client pool."""
        ref = str(model_ref or settings.llm_model).strip()
        if "/" not in ref:
            return None
        provider_id, model_id = ref.split("/", 1)
        # Read a single registry reference; hot-reload swaps it atomically.
        snapshot = model_pool.registry
        provider = snapshot.providers.get(provider_id)
        if provider is None:
            return None
        spec = provider.models.get(model_id)
        if spec is None:
            return None
        return (
            int(spec.context),
            spec.max_input_tokens or provider.max_input_tokens,
            float(provider.chars_per_token or 0.6),
        )

    subagent_runner = SubAgentRunner(
        llm=llm,
        registry=registry,
        session_store=session_store,
        # L01: 子代理沿用与主 run 同一轮次预算契约（保留现行限制，不放开无界）。
        max_iterations=settings.max_iterations,
        tool_execution_root=str(settings.audit_dir / "tool_execution"),
        artifact_store=_artifact_store,
        provider_call_coordinator=provider_call_coordinator,
        llm_resolver=model_pool.get_client,
        role_clients_resolver=model_pool.role_client_snapshot,
        fallback_clients_resolver=model_pool.fallback_client_snapshot,
        context_limits_resolver=_child_context_limits,
        archive_store=archive,
        parent_session_provider=_subagent_parent_session,
        project_coordinator=_fleet_coordinator,
    )
    # Host review and receipt issuance share a single trusted process boundary.
    _wire_host_review_and_verify(registry, _host_review, subagent_runner, settings, _escalation_store, engine)
    # nonblocking child 在 spawn 工具返回后仍属于 parent lifecycle；Stop 必须
    # 通过 session-level hook 继续精确取消，不能依赖 spawn tool active future。
    # Web 谱系面与 coordination_status 的 running 段都在这个装配点接线。
    _wire_coordination_sources(correction_ctx, engine, subagent_runner, _job_registry, registry)
    registry.register(
        # EVO-20261108-b5fead21 ③: 注入本地 skills 目录提供器，spawn 派单时对
        # 引用了被完整性门禁隐藏技能的任务文本做前置披露警告（纯披露不拦截）。
        SpawnSubAgentTool(
            subagent_runner,
            skills_dir_provider=lambda: str(getattr(_runtime_paths, "skills_dir", "") or ""),
        )
    )
    # E5, EVO-20261012-65475c5a: child 只读墙钟等待原语（可取消 + 每 child 累计预算）。
    registry.register(WaitTool())
    # Agent Communication Contract：统一 agent↔agent 通信 + 显式 child result 查询。
    # 旧 subagent_report 公共工具已退休，不保留第二套投递路径。
    registry.register(AgentMessageTool(subagent_runner))
    registry.register(SubAgentResultTool(subagent_runner))
    # fleet slice 3: 子代理 fleet 租约磁盘事实（expires_at/expired）只读工具面。
    registry.register(SubAgentLeaseTool(subagent_runner))
    # fleet slice 5 (G3): 拓扑 + 租约合并只读视图（跨会话接管/前情 children/超期可回收判断）。
    registry.register(SubagentTopologyTool(subagent_runner))
    # EVO-20260914-e6b8aa22: 终止 child 的有界同会话续话（程序侧硬预算/窗口）。
    registry.register(AgentFollowupTool(subagent_runner))
    engine._tool_receipt_committed_hook = subagent_runner.settle_committed_receipt

    # task_quality 六路径装配（2026-08-17，D3 定案: 动态开关默认关零回归）:
    # 路径 A 预检层注入 ToolRegistry（安全检查前拦截参数错误）；
    # 路径 I FixLoopTool 注册（子代理内修复，P0-D1）。
    from llm_loop.task_quality.error_locate import ErrorLocator
    from llm_loop.task_quality.fix_loop import FixLoopTool
    from llm_loop.task_quality.precheck import PreCheckLayer

    _event_store = _build_event_store(settings)
    # 预检层（动态开关读取 runtime；关闭时 check 恒放行 = 零回归）
    registry.precheck_layer = PreCheckLayer(
        event_store=_event_store,
        session_id="",
        enabled_fn=lambda: getattr(runtime, "precheck_enabled", False),
    )
    # FixLoopTool（动态开关：关闭时 execute 回执未启用）
    registry.register(
        FixLoopTool(
            registry=registry,
            subagent_runner=subagent_runner,
            error_locator=ErrorLocator(event_store=_event_store),
            event_store=_event_store,
            audit_dir=settings.audit_dir,
            enabled_fn=lambda: getattr(runtime, "fix_loop_enabled", False),
        )
    )
    logger.info(
        "task_quality 装配完成: precheck_layer + fix_loop 已注册（开关经 adjust_strategy 动态控制）"
    )
    # EVO-20260814 P1-B: 工作流编排（parallel 聚合 / pipeline 串联，对齐 Harness 多 Agent 编排）
    workflow_tool = WorkflowRunTool(subagent_runner)
    registry.register(workflow_tool)
    # DSH-ORCHESTRATION（2026-08-16）: 调度 DeepSeek Harness headless 执行任务（进程级子代理）
    registry.register(DshTaskTool())
    registry.register(DshSessionReadTool(dsh_home=settings.tool_runtime.dsh_home))

    # CodeArts 子 Agent 调度集成（design.md §2.1.2，缺省 fail-open 零装配）
    # CODEARTS_ENABLED=false 或凭证缺失/校验失败 → 跳过装配 + 日志标注，主运行时零回归
    _assemble_codearts(settings, registry, session_store, engine, workflow_tool)

    # 任务12（§5.12）: 启动时残留 run 巡检——超过 STALE_RUN_INSPECT_HOURS 无活跃的后台
    # run 输出 WARN 清单供运维决策（压测残留清理入口 runner.stop）。fail-open 不阻断启动。
    try:
        runner = getattr(engine, "runner", None)
        if runner is not None and getattr(runner, "enabled", False):
            runner.inspect_stale_runs()
    except Exception:  # noqa: BLE001 — 巡检失败不影响启动
        logger.debug("启动残留 run 巡检失败（忽略）", exc_info=True)

    # Runtime causality snapshot is process/startup observability only.  It is
    # computed after the complete tool registry is assembled and never injected into prompts.
    try:
        engine._runtime_causal_snapshot = build_runtime_causal_snapshot(settings, registry)
    except Exception:  # noqa: BLE001 - observability must never block engine startup
        engine._runtime_causal_snapshot = None

    return engine


def _assemble_codearts(
    settings: Settings,
    registry: ToolRegistry,
    session_store: Any,
    engine: Any,
    workflow_tool: Any = None,
) -> None:
    """装配 CodeArts 子 Agent 调度集成（fail-open 全分支覆盖）.

    分支:
    1. settings.codearts.enabled == False → 跳过 + 日志标注"总开关关闭"
    2. 凭证缺失 → 跳过 + 日志标注"缺凭证"
    3. 凭证校验失败 → 跳过 + 日志标注"凭证校验失败: <原因>"
    4. 校验通过 → 构造调度核心 + 注册 4 工具 + 接管在途委派

    全分支 fail-open 不阻断主运行时启动。
    """
    ca = settings.codearts
    if not ca.enabled:
        logger.info("CodeArts 集成未装配（总开关关闭）")
        return
    if not ca.has_credential():
        logger.info("CodeArts 集成未装配（缺凭证：未配置 AK/SK 或 IAM token）")
        return
    try:
        from llm_loop.codearts.audit import AuditLogger
        from llm_loop.codearts.client import HttpxCodeArtsClient
        from llm_loop.codearts.collector import ResultCollector
        from llm_loop.codearts.credential import CredentialError, EnvCredentialProvider
        from llm_loop.codearts.handle import HandleRegistry
        from llm_loop.codearts.risk import PatternRiskClassifier
        from llm_loop.codearts.scheduler import CodeArtsScheduler
        from llm_loop.codearts.sync import PollingSynchronizer
        from llm_loop.tools.builtin.codearts_cancel import CodeArtsCancelTool
        from llm_loop.tools.builtin.codearts_capability import CodeArtsCapabilityTool
        from llm_loop.tools.builtin.codearts_dispatch import CodeArtsDispatchTool
        from llm_loop.tools.builtin.codearts_status import CodeArtsStatusTool
    except ImportError as exc:
        logger.warning("CodeArts 集成模块导入失败（fail-open）: %s", exc)
        return

    try:
        credential_provider = EnvCredentialProvider(ca)
        client = HttpxCodeArtsClient(ca)
        # 凭证轻量校验
        if not credential_provider.validate(ca.region):
            logger.warning("CodeArts 凭证校验失败: region=%s（跳过装配）", ca.region)
            return
        event_store = _build_event_store(settings)
        handle_registry = HandleRegistry(event_store, max_concurrent=ca.max_concurrent)
        risk_classifier = PatternRiskClassifier(registry.safety)
        audit_logger = AuditLogger(settings.audit_dir)
        state_synchronizer = PollingSynchronizer(
            client, credential_provider, handle_registry, event_store, ca
        )
        result_collector = ResultCollector(
            client,
            event_store,
            result_max_bytes=ca.result_max_bytes,
            max_retries=ca.max_retries,
        )
        # 审批回调：CLI 交互模式注入 notify.confirm；Web/飞书/测试不注入 → fail-closed
        approval_callback = _build_codearts_approval_callback(settings)
        scheduler = CodeArtsScheduler(
            config=ca,
            credential_provider=credential_provider,
            client=client,
            handle_registry=handle_registry,
            state_synchronizer=state_synchronizer,
            result_collector=result_collector,
            risk_classifier=risk_classifier,
            audit_logger=audit_logger,
            event_store=event_store,
            safety_guard=registry.safety,
            approval_callback=approval_callback,
        )
        registry.register(CodeArtsDispatchTool(scheduler))
        registry.register(CodeArtsStatusTool(scheduler))
        registry.register(CodeArtsCancelTool(scheduler))
        registry.register(CodeArtsCapabilityTool(scheduler))
        # 进程重启接管在途委派（spec §4.2.2，接管时延上限 60s）
        recovered = scheduler.recover_in_flight()
        if recovered > 0:
            logger.info("CodeArts 集成已装配，接管 %d 个在途委派", recovered)
        else:
            logger.info("CodeArts 集成已装配（4 工具已注册）")
        # 挂载到 engine 供自省/热加载
        engine.codearts_scheduler = scheduler  # type: ignore[attr-defined]
        # 注入 workflow_run 工具以支持 executor="codearts" 步骤
        if workflow_tool is not None:
            workflow_tool._codearts_scheduler = scheduler  # noqa: SLF001
    except CredentialError as exc:
        logger.warning("CodeArts 凭证校验失败: %s（跳过装配）", exc)
    except Exception as exc:  # noqa: BLE001 — 装配失败不阻断启动
        logger.warning("CodeArts 集成装配失败（fail-open）: %s", exc, exc_info=True)


def _build_codearts_approval_callback(settings: Settings) -> Any:
    """构造 CodeArts 高风险动作审批回调.

    CLI 交互模式 → 注入 notify.confirm 回调（osascript 授权弹窗）。
    Web/飞书/测试模式 → 返回 None（fail-closed，灾难性动作默认拒绝）。
    """
    # 仅 CLI 模式注入回调（RUN_MODE != standard 时也可注入，但 Web/飞书不注入）
    # 判定依据：是否有交互终端 + 非 Web/飞书进程
    import sys

    if not sys.stdin.isatty():
        return None  # 无人值守模式 fail-closed
    try:
        from llm_loop.notify import confirm

        def _approval(action_desc: str, risk_reason: str) -> bool:
            message = f"CodeArts 高风险动作审批:\n动作: {action_desc[:200]}\n风险: {risk_reason[:200]}\n是否放行?"
            return confirm("CodeArts 审批", message)

        return _approval
    except ImportError:
        return None


def _build_event_store(settings: Settings) -> Any:
    """装配 D1 事件日志存储（EventStore，单一真相源）.

    默认开启（EVENT_LOG_ENABLED=1）；关闭时事件写入零行为零回归。
    会话存储与 engine 共享同一实例，保证事件 seq 续号一致。

    P1-1(2026-08-15，审计发现 #9)：接线 RotateManager——append 在同一把会话锁内
    自动检查大小/天数触发滚动（此前仅 CLI event-rotate-status 读段清单，生产
    永不滚动）。rotate_on_session_end 保留为 RotateManager 能力（当前无"会话
    结束"信号源，引擎在 run 末做检查钩子，不做强制滚动——如实标注）。
    """
    from llm_loop.event_log.rotate import RotateManager
    from llm_loop.event_log.store import EventStore

    store = EventStore(settings.event_logs_dir, enabled=settings.event_log_enabled)
    if settings.event_log_enabled:
        store.set_rotate_manager(
            RotateManager(
                store,
                rotate_bytes=settings.event_log_rotate_bytes,
                rotate_days=settings.event_log_rotate_days,
                rotate_on_session_end=settings.event_log_rotate_on_session_end,
            )
        )
    return store


def _build_fault_classifier() -> Any:
    """装配故障可自愈性分类器（M12 T49 / design 5.1，FR-AUTO-SELFHEAL-02）.

    M22 config 审计补齐: 生产路径此前未装配（loop 构造参数恒 None → 故障反馈降级），
    与 tests/conftest.py 测试路径一致装配，故障反馈含分类建议（M18 AA12 保留语义）。
    """

    from llm_loop.feedback.fault_classifier import FaultClassifier

    return FaultClassifier()


def _build_selfheal_budget(settings) -> Any:
    """装配自愈尝试预算（M12 T49 / design 5.1，FR-AUTO-SELFHEAL-03）.

    预算上限读 config: selfheal_max_attempts（SELFHEAL_MAX_ATTEMPTS）/ selfheal_max_per_round
    （SELFHEAL_MAX_PER_ROUND，tasks.md:852 权威命名）。生产路径补齐装配（与 conftest 一致）。
    """
    from llm_loop.feedback.selfheal_budget import SelfHealBudget

    return SelfHealBudget(
        max_attempts=getattr(settings, "selfheal_max_attempts", 3),
        max_per_round=getattr(settings, "selfheal_max_per_round", 6),
    )


def assemble_effective_model_status(
    registry_snapshot: Any,
    label: str,
    scope: str,
    source: str,
) -> dict[str, Any]:
    """组装当前生效模型的状态事实（ASSESS-20261008 BUG-07）.

    事实分层（同一状态里可区分，不虚构）:
    - llm_base_url / llm_base_url_kind: registry 路由声明（无凭证化）;
    - llm_dial_target: 最近一次实际构造 client 时的拨号目标观测（仅当 local
      直连发现发生改写才记录; None = 与路由一致或未观测到）。
    状态查询只读观测映射，不触发服务发现、无新副作用；保密字段（userinfo/
    query/api_key）不进入输出。§7.3 身份绑定: llm_dial_target 按 registry_snapshot
    （本次状态的 authority 实例）身份读取，跨 registry / run 不串扰。
    """
    if registry_snapshot is None:
        return {
            "llm_model": label,
            "llm_base_url": None,
            "llm_base_url_kind": None,
            "llm_dial_target": None,
            "llm_provider": None,
            "llm_config_scope": scope,
            "llm_config_source": "run_registry_unavailable" if scope == "current_run" else source,
        }
    try:
        pid, mid = registry_snapshot.resolve(label)
        provider = registry_snapshot.providers[pid]
        return {
            "llm_model": f"{pid}/{mid}",
            "llm_base_url": public_url(provider.base_url),
            "llm_base_url_kind": "registry_route",
            "llm_dial_target": dial_target_observation(registry_snapshot, pid, mid),
            "llm_provider": pid,
            "llm_config_scope": scope,
            "llm_config_source": source,
        }
    except Exception:  # noqa: BLE001 — unresolved current fact stays explicit
        return {
            "llm_model": label,
            "llm_base_url": None,
            "llm_base_url_kind": None,
            "llm_dial_target": None,
            "llm_provider": None,
            "llm_config_scope": scope,
            "llm_config_source": source,
        }


def _build_memory_stats_fn(memory) -> Any:
    """构造 memory_stats_fn 闭包（M18 AA10: 记忆统计真实数据，fail-open）.

    memory 为 MemoryStore（count/all 接口）；闭包内 try/except：异常 → 如实标注"读取失败"，
    不抛穿 architecture_status（DFX-REL-09）。
    """

    def _memory_stats() -> dict:
        try:
            entries = memory.all()
            stats = {
                "entries": memory.count(),
                "recent": [
                    {"content": str(e.content)[:80], "type": getattr(e, "entry_type", "")}
                    for e in entries[-3:]
                ],
            }
            # EVO-20260816-fcdbe2e9: 升格判据量化事实源（实际注入次数降序，无注入记录→空列表如实）
            try:
                stats["top_injected"] = memory.top_injected(limit=5)
            except AttributeError:
                stats["top_injected"] = []  # 旧 store 无该方法 → 如实空列表（不伪造）
            return stats
        except Exception as exc:  # noqa: BLE001 — 读取失败如实标注（fail-open）
            return {"note": f"读取失败: {type(exc).__name__}: {exc}", "entries_hint": None}

    return _memory_stats


def _build_config_status_with_evolution(
    settings,
    model_registry_resolved: bool,
    *,
    effective_model_status_fn: Callable[[], dict[str, Any]] | None = None,
) -> Any:
    """构造 config_status 闭包: to_status_dict + evolution_summary（M17 FR-REVIEW-AI-05）.

    演进状态摘要（executing/pending_review 计数 + recent 摘要）为信息提供（非约束）；
    store.list() 异常 → evolution_summary.error 如实标注（fail-open，DFX-REL-08），不抛穿。
    P1-4（审计 #13）: model_registry_resolved 由 build_engine 装配期 resolve 结果注入
    （不在闭包内重算, 避免与装配期结果不一致）——resolve 失败时 AI 可经 architecture_status
    感知"配置模型未生效", 成功时为 true（如实标注, 不伪造）.
    """
    from llm_loop.introspection.evolution import EvolutionStore

    def _config_status() -> dict:
        base = settings.to_status_dict()
        # Keep the startup/env facts under explicit names.  The legacy top-level
        # llm_model/base_url fields are overwritten below with the mechanically
        # effective registry route when that fact is available.
        base["llm_model_configured"] = str(base.get("llm_model") or "")
        base["llm_base_url_configured"] = str(base.get("llm_base_url") or "")
        if effective_model_status_fn is not None:
            try:
                effective = effective_model_status_fn() or {}
            except Exception:  # noqa: BLE001 — introspection failure stays explicit/unknown
                effective = {}
            for key in (
                "llm_model",
                "llm_base_url",
                "llm_provider",
                "llm_config_scope",
                "llm_config_source",
            ):
                if key in effective:
                    base[key] = effective[key]
        # P1-4: startup model registry resolve result remains a separate startup fact.
        base["model_registry_resolved"] = model_registry_resolved
        try:
            store = EvolutionStore(settings.audit_dir)
            items = store.list()
            counts = {"total": 0, "pending_review": 0, "accepted": 0, "executing": 0, "executed": 0}
            for it in items:
                counts["total"] += 1
                st = it.get("status", "")
                if st in counts:
                    counts[st] += 1
            base["evolution_summary"] = {
                "total": counts["total"],
                "pending_review": counts["pending_review"],
                "accepted": counts["accepted"],
                "executing": counts["executing"],
                "executed": counts["executed"],
                "recent": [
                    {
                        "id": it.get("id", ""),
                        "status": it.get("status", ""),
                        "content": str(it.get("content", ""))[:80],
                    }
                    for it in items[-3:]
                ],
            }
        except Exception as exc:  # noqa: BLE001 — 读取失败如实标注不抛穿（fail-open）
            base["evolution_summary"] = {
                "error": f"读取失败: {type(exc).__name__}: {exc}",
                "note": "演进状态摘要不可用，请改用 search_records(kind=evolution) 查询。",
            }
        return base

    return _config_status


def _build_pending_actions_fn(settings) -> Any:
    """构造待办聚合闭包（T4: 纯聚合无判断，spec.md 5.3.1 / design.md §2.4.3）.

    聚合 evolution_summary（executing/pending_review 计数）为 pending_actions 维度；
    只计数 + 拼接 hint，不做决策；读取失败 fail-open 计数字段 null + note 标注。
    """
    from llm_loop.introspection.evolution import EvolutionStore

    def _aggregate() -> dict:
        try:
            store = EvolutionStore(settings.audit_dir)
            items = store.list()
            _sid = str(current_session_id_ctx.get() or "")
            # Capability-bearing executing hints are session-owned facts.  Human
            # pending-review count may remain global because it does not grant a model tool.
            executing = sum(
                1
                for it in items
                if it.get("status") == "executing"
                and _sid
                and str(it.get("session_id", "") or "") == _sid
            )
            pending_review = sum(1 for it in items if it.get("status") == "pending_review")
        except Exception as exc:  # noqa: BLE001 — 聚合失败如实标注（fail-open）
            return {
                "executing_evolutions": None,
                "pending_reviews": None,
                "pending_self_evals": None,
                "hint": None,
                "capability_requirements": (),
                "note": f"演进待办聚合失败: {type(exc).__name__}: {exc}",
            }
        hint_parts: list[str] = []
        if executing:
            hint_parts.append(f"{executing} 项演进执行中（可经 evolution_complete 登记）")
        if pending_review:
            hint_parts.append(f"{pending_review} 项演进待审阅")

        # EVO-20260920-213965a1 案2: 跨会话可见化——wake 降级通知与失败的
        # 服务控制动作进入 pending 投影，下一会话直接读到 sid/时间/原因，
        # 不再零可见。两段各自 fail-open，不侵蚀上方演进计数。
        scan_data_dir = getattr(settings, "data_dir", None)
        degraded_wake_notify = (
            _scan_degraded_wake_notify(scan_data_dir) if scan_data_dir else []
        )
        failed_service_actions = (
            _scan_failed_service_actions(scan_data_dir) if scan_data_dir else []
        )
        # EVO-20261017-53c394bd C1 观测通道：未确认/已升级的压缩恢复门
        # 进入 pending 投影（degraded_wake_notify 同款通知槽；file-scan fail-open）。
        pending_compaction_gates = (
            _scan_pending_compaction_gates(scan_data_dir) if scan_data_dir else []
        )
        # EVO-20261112-fd945e83（D8）：已验证发布完成、待收口的 update 动作进入
        # pending 投影（与 engine 侧通知共用单源扫描；fail-open）。
        publish_closeout_pending = (
            _scan_publish_closeout_pending(scan_data_dir) if scan_data_dir else []
        )
        # EVO-20261105-7eb1e99f(b)：TTL 到期的确认门在 pending_actions 状态
        # 装配时收终态并清理状态文件（复用 superseded 语义；manifest 保留；
        # 幂等，无过期文件时零写入）。投影扫描本就过滤 TTL 外文件，收割置后
        # 不影响投影结果；收割自身 fail-open，不侵蚀上方计数。
        if scan_data_dir:
            _expire_stats = _expire_stale_compaction_gates(scan_data_dir)
            # P2-1：只在确有清理时记日志——kept>0（存在任一状态文件）不触发
            if (
                _expire_stats.get("superseded_expired")
                or _expire_stats.get("terminal_removed")
                or _expire_stats.get("stale_unparseable_removed")
            ):
                logger.info("compaction gate lifecycle expire: %s", _expire_stats)

        if degraded_wake_notify:
            hint_parts.append(
                f"{len(degraded_wake_notify)} 个 wake 降级通知待处理（原因见 degraded_wake_notify）"
            )
        if failed_service_actions:
            hint_parts.append(
                f"{len(failed_service_actions)} 个服务控制重启动作 failed 待确认"
                "（verify_acknowledge accept 确认；superseded=已被新代接管）"
            )
        if pending_compaction_gates:
            # P2-4（五轮复审）：分状态计数——degraded（快照降级，未开确认门）
            # 与 pending/escalated（确认门）语义不同，不得混计为"未闭合"。
            n_by_state: dict[str, int] = {}
            for g in pending_compaction_gates:
                n_by_state[str(g.get("state"))] = n_by_state.get(str(g.get("state")), 0) + 1
            parts = [
                f"{k}={v}" for k, v in n_by_state.items() if v
            ]
            hint_parts.append(
                f"压缩恢复门：{'，'.join(parts)}"
                "（详情见 pending_compaction_gates；degraded=快照降级未开确认门）"
            )
        if publish_closeout_pending:
            hint_parts.append(
                f"{len(publish_closeout_pending)} 个已验证发布完成待收口"
                "（详情见 publish_closeout_pending；按 PLAN D1 第 2–5 步收口"
                "或执行 scripts/promo_closeout.py，成功即闭合）"
            )
        return {
            "executing_evolutions": executing,
            "pending_reviews": pending_review,
            "pending_self_evals": 0,
            "hint": "；".join(hint_parts) if hint_parts else None,
            # R2 P0-1: hint 文案与结构化字段同一函数产出（§5.7.1-2a；executing>0 → evolution_complete）
            "capability_requirements": ("evolution_complete",) if executing else (),
            "degraded_wake_notify": degraded_wake_notify,
            "failed_service_actions": failed_service_actions,
            "pending_compaction_gates": pending_compaction_gates,
            "publish_closeout_pending": publish_closeout_pending,
            "note": None,
        }

    return _aggregate


def _build_loop_signal_detector(data_dir: str | Path | None = None) -> Any:
    """Build the opt-in operator helper with the resolved runtime data owner."""
    from llm_loop.introspection.loop_signals import LoopSignalDetector

    return LoopSignalDetector(data_dir=data_dir)


def _make_tool_call(name: str, arguments: dict):
    import time

    from llm_loop.core.message import ToolCall

    # M18 AA14: time_ns 唯一后缀（协议 C3: tool_call_id 不得重复；参考 M16 eval_id 唯一性修复）
    return ToolCall(id=f"retry-{name}-{time.time_ns()}", name=name, arguments=arguments or {})


def _sum_archive_stats(archive: Any) -> dict:
    """汇总全部会话压缩档案统计（供 architecture_status context_usage）."""
    total_count = 0
    total_chars = 0
    try:
        for sid in archive.session_ids():
            stats = archive.stats(sid)
            total_count += stats["archived_count"]
            total_chars += stats["archived_chars"]
    except Exception:
        return {"archived_count": total_count, "archived_chars": total_chars}
    return {"archived_count": total_count, "archived_chars": total_chars}
