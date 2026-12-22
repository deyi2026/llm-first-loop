"""Mechanical shared-service lifecycle authority for LFL Web/Feishu.

This module deliberately separates three things:

* ``ManagedServiceDeployment`` is operator-published desired deployment identity.
  PID/process observations never create or change that authority.
* ``ManagedServiceMutationGuard`` is a narrow accident fence for generic shell
  execution.  It blocks known LFL shared-service lifecycle mutations and points
  callers at the dedicated ``service_control`` tool; it is not an OS sandbox.
* service-control actions are durable before a detached worker may execute the
  official restart script.  The worker derives code/runtime roots only from the
  desired deployment record, never from caller cwd or inherited business env.
  Restarts execute two-phase: waiting (requester exit, target idle) holds no
  lifecycle lease so publication is never blocked by a waiting action; the
  physical restart runs under the lifecycle lease with a fresh generation
  check.

The model still decides whether a restart is useful.  Program code owns only the
physical authority boundary and exact generation/root binding.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import json
import logging
import math
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any, Literal, cast

from llm_loop.resources.foreground import active_run_locks
from llm_loop.runtime.admission_barrier import (
    AdmissionBarrierRegistry,
    BarrierConflictError,
)
from llm_loop.runtime.feishu_compensation_reader import read_compensation_records
from llm_loop.runtime.git_anchor import with_git_anchor
from llm_loop.runtime.learning_idle import learning_busy_reason, learning_busy_reason_for_display
from llm_loop.runtime.package_identity import installed_identity
from llm_loop.runtime.service_control_derivation import (
    RestartTargetDerivation,
    derive_restart_target,
)
from llm_loop.runtime.webui_provenance import verify_webui_source_binding
from llm_loop.runtime.wheel_identity import manifest_identity_problems, read_release_identity
from llm_loop.timekeeping import system_local_now

_DEPLOYMENT_SCHEMA = "managed-service-deployment/v1"
# DESIGN-20261107 §3.2（v0.2）：v2 显式声明 artifact_kind（source_checkout |
# wheel_release）。wheel 身份 = version + wheel_sha256 + release_dir + package
# manifest，绝不伪造 git_head；source 语义与 v1 完全一致（原逻辑保留）。
_DEPLOYMENT_SCHEMA_V2 = "lfl.managed-service-deployment/v2"
_ARTIFACT_KIND_SOURCE = "source_checkout"
_ARTIFACT_KIND_WHEEL = "wheel_release"
_DEPLOYMENT_V2_FIELDS = frozenset(
    {
        "schema",
        "artifact_kind",
        "deployment_id",
        "generation",
        "git_head",
        "code_root",
        "runtime_root",
        "data_dir",
        "webui_artifact_sha256",
        "version",
        "wheel_sha256",
        "release_dir",
    }
)

logger = logging.getLogger(__name__)
_ACTION_SCHEMA = "service-control-action/v1"
_DEPLOYMENT_FIELDS = frozenset(
    {
        "schema",
        "deployment_id",
        "generation",
        "git_head",
        "code_root",
        "runtime_root",
        "webui_artifact_sha256",
    }
)
_ACTION_FIELDS = frozenset(
    {
        "schema",
        "action_id",
        "action",
        "target",
        "deployment_id",
        "deployment_generation",
        "requester_session_id",
        "status",
        "created_at",
        "updated_at",
        "detail",
    }
)
# v1 只读兼容：以下字段是 SPEC lifecycle_agency 新增的可选证据/出口字段，
# 旧记录缺失时按空值解析；存在时严格解析。新增必填字段才递增 schema 版本，
# 这里全部可选，故仍为 v1 且双向可读（design 2.2.1）。
_ACTION_OPTIONAL_FIELDS = frozenset(
    {
        "stage_fact",
        "reason_ref",
        "model_override",
        "verify_evidence",
        "verify_verdict",
        "origin",
        # svc_deploy N2: 被拒动作的可执行下一步（JSON 数组文本），与既有 6 项
        # 同族同层；旧记录缺失即空值，不递增 schema 版本。
        "next_step",
        # EVO-20260924-8266b693 B: failed 动作"待确认"闭合戳；旧记录缺失即未确认。
        "acknowledged_at",
        # 生命周期加固（GOAL-20261008-f143e051）：执行 worker pid；旧记录缺失即 0
        # （未知，reaper 回退旧 2100s 时窗）。
        "worker_pid",
        # EVO-20261106-fbcfb3e6: 自动复核（可选参数字段；旧记录缺失即默认）。
        "auto_verify",
        "auto_verify_receipt",
        "task_lease_id",
        "task_owner_session_id",
        "task_worktree",
    }
)
_MANAGED_SERVICES = ("web", "feishu", "wecom", "learning")
# restart all 的**物理执行面/核验面/回执归属面**：四服务（含 wecom）。
# 契约沿革：Owner 2026-12-16 00:45 步骤1 已把 scripts/restart_mirror.sh 的
# all 分支物理面扩为四服务（旧「all 不含 wecom 不踢长连接」被显式取代，脚本
# 级锚 tests/wecom/test_restart_mirror_wecom.py
# ::test_wecom_branch_in_all_batch_stop_then_start）；随后 Owner 明确要求
# 「四服务身份、进程和健康状态通过后自动登记真实成功回执」——核验面/回执
# 归属面随之对齐为四服务（不再保留 wecom applies=False 的 3/4 错位）。
# 历史教训（2026-11-02）：核验面曾与脚本执行面错位导致 all 连续 11 次
# gen363→373 全判 failed；现在脚本物理面、核验面、屏障面、status 覆盖面统一
# 为 `_MANAGED_SERVICES`，新增服务只改这一处即可保持一致。
_RESTART_ALL_BATCH = _MANAGED_SERVICES
# wheel/systemd 安装形态只管理 web/feishu/learning 三个单元（installation.py 的
# _MANAGED_UNIT_NAMES 无 wecom）；all 在该形态下只能核验/归属这三个服务，
# 不得把不存在的 wecom 单元认证为已重启。
_WHEEL_RESTART_ALL_BATCH = ("web", "feishu", "learning")
_ACTION_TARGETS = ("web", "feishu", "wecom", "learning", "all")
_ACTION_STATUSES = frozenset(
    {
        "accepted",
        "waiting_for_requester_exit",
        "waiting_for_idle",
        "running",
        # design 2.1.3.4: 两个**非终态**中间态承载"证据 ≠ 裁决"——
        # restarted=物理完成、verify_evidence_ready=证据就绪待模型裁决。
        "restarted",
        "verify_evidence_ready",
        # EVO-202614-e838325d：starting=进程存活但 warmup+WS 未完成（rc=3 超窗）——
        # 非终态中间态：屏障 keep、不触发回滚，由运行期对账（心跳/接管）继续观察。
        "starting",
        "succeeded",
        "failed",
    }
)

# Two-phase restart waiting budgets (seconds). Waiting phases deliberately run
# WITHOUT the global lifecycle lease: publishing a desired deployment must
# never be blocked by a restart action that is merely waiting for its
# requester session to finish or for the target to become idle. Both waits
# fail closed; there is no model-side force-through path.
_REQUESTER_EXIT_POLL_S = 2.0
_REQUESTER_EXIT_TIMEOUT_S = 900.0
_IDLE_POLL_S = 5.0
_IDLE_TIMEOUT_S = 900.0
_STALE_WAITING_MARGIN_S = 300.0
# 生命周期加固（GOAL-20261008-f143e051）：waiting action 带 worker_pid 时，
# reaper 可按进程存活判定提前回收——dead-pid 宽限覆盖 poll 间隔与 stamp 延迟，
# 把 caller 超时杀 worker 的锁死窗口从最长 2100s 收缩到秒级。
_STALE_PID_GRACE_S = 30.0
# B/reaper accepted 覆盖（2026-10-14 终审必补项）：worker 在盖章 pid 前死亡
# （spawn→入口的 kill-9/OOM 窗口）会卡死 accepted——此前 reaper 谓词不含
# accepted，死 pid 快路径与 2100s 兜底双双跳过，屏障永久占坑。盖章在 worker
# 入口第一步，正常秒级完成；超此宽限仍无 pid 判定孤儿回收。误杀面（慢启动
# worker 事后恢复）由等待循环入口守卫兜住：终态即零续写退出。
_STALE_ACCEPTED_NO_PID_GRACE_S = 120.0
# lifecycle_agency L6/L7（已删除）: 旧 `_VERIFY_MAX_ATTEMPTS=2` 让程序据核验
# 结论自动重跑脚本并自动判终态——这是程序替模型做策略判断（违反 Q5），也是
# "判据缺失被当失败"的来源。现 `_verify_restart_targets` 只产三态证据
# （confirmed_ok/confirmed_fail/criterion_absent），重跑由模型经
# verify_acknowledge 显式发起；判据缺失不否决。
_VERIFY_POLL_S = 2.0
_VERIFY_TIMEOUT_S = 180.0
_VERIFY_MANIFEST_WAIT_S = 2.0
# starting 延迟核验的健康判据参数：桥心跳超过 2 个 30s 写周期判 stale；
# web HTTP 探针使用短超时（不阻塞 bounded tick）。
_BRIDGE_HEARTBEAT_STALE_S = 120.0
_HEALTH_HTTP_TIMEOUT_S = 1.5

# §8.2: 准入屏障覆盖目标服务的全部入口——target=all 覆盖全部受管服务。
_MANAGED_SERVICE_NAMES = ("web", "feishu", "wecom", "learning")

# lifecycle_agency L4（已删除）: 旧 `_RESTART_PRECHECK_FAILED_MARKERS` 白名单用
# detail 文本猜测"本次失败是否零物理副作用"——程序在做语义判断（违反 Q5）。
# 现改由脚本产出结构化 `stage_fact`（not_started/…/started），worker 只读该
# 字段：stage_fact == not_started 即零副作用，可释放屏障；其余按事实 keep。
# 新增失败形态不再需要扩白名单（消除 2026-09-22 13:20 的"白名单死窗"）。
# §6 路径契约：回执相对路径单源常量，经 build_restart_plan 的
# LFL_RESTART_RECEIPT_REL 注入脚本；脚本侧回退默认值必须与此字节一致，
# 禁止任何一侧另行猜路径发现。
_RESTART_RECEIPT_REL = "data/restart-receipt.json"

# --------------------------------------------------------------------------
# 门禁分级静态声明（design 2.1.3.2 / SPEC lifecycle_agency 任务 1.2）
#
# 这是**静态声明**而非运行时裁决：把"硬拒还是降级、有没有模型出口"收敛为
# 可审计常量，取代散落在 case 分支里的隐式顺序。分级依据只有两条：
#   ① 该事实是否可被模型通过现有工具改变？
#   ② 该事实是否是不可协商的物理/授权边界？
#
# physical_impossible / identity_conflict 保留硬拒，且 **不得** 被 override
# 穿透（命中时返回明确拒绝理由，不静默）。其余为 consistency：门禁降级为
# 证据呈现，模型可经结构化出口举证推进。
# --------------------------------------------------------------------------
GATE_CLASS_PHYSICAL_IMPOSSIBLE = "physical_impossible"
GATE_CLASS_IDENTITY_CONFLICT = "identity_conflict"
GATE_CLASS_CONSISTENCY = "consistency"

_NO_OVERRIDE_CLASSES = frozenset(
    {GATE_CLASS_PHYSICAL_IMPOSSIBLE, GATE_CLASS_IDENTITY_CONFLICT}
)


@dataclass(frozen=True)
class GateClassification:
    """One gate's static class + the model-callable exit that satisfies it."""

    gate: str
    category: str
    exit_action: str
    script_gate: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "gate": self.gate,
            "category": self.category,
            "exit_action": self.exit_action,
            "script_gate": self.script_gate,
            "reason": self.reason,
        }

    @property
    def override_allowed(self) -> bool:
        return self.category not in _NO_OVERRIDE_CLASSES


_GATE_CLASSIFICATION_ENTRIES: tuple[GateClassification, ...] = (
    GateClassification(
        gate="waiting_for_requester_exit",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="override",
        script_gate="",
        reason="requester 会话是否仍在跑是可被模型举证的状态，不应是唯一出路",
    ),
    GateClassification(
        gate="waiting_for_idle",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="override",
        script_gate="",
        reason="目标忙碌是可被机械复验/模型举证的运行时状态",
    ),
    GateClassification(
        gate="precheck:artifact",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="update",
        script_gate="webui_artifact_preflight",
        reason="产物缺失是模型可通过构建修复的状态；应给缺失清单而非硬拒",
    ),
    GateClassification(
        gate="precheck:service_binding",
        category=GATE_CLASS_IDENTITY_CONFLICT,
        exit_action="",
        script_gate="service_control_binding",
        reason="desired 绑定是身份事实，漂移后果不可逆；模型须重新 publish",
    ),
    GateClassification(
        gate="precheck:active_run",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="override",
        script_gate="active_run_precheck",
        reason='"无法确认"≠"忙碌"；模型可举证推进',
    ),
    GateClassification(
        gate="precheck:dual_root",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="override",
        script_gate="dual_root",
        reason="树脏/嵌套是模型可解释的状态，可举证",
    ),
    GateClassification(
        gate="precheck:dual_root_identity",
        category=GATE_CLASS_IDENTITY_CONFLICT,
        exit_action="",
        script_gate="dual_root",
        reason="根身份不可解析时无法安全执行物理重启；程序无可替代",
    ),
    GateClassification(
        gate="precheck:root_source",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="override",
        script_gate="root_source",
        reason="显式根已确认时，环境残留只应是告警证据而非硬拒",
    ),
    GateClassification(
        gate="precheck:knowledge_binding",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="override",
        script_gate="knowledge_binding_preflight",
        reason="保留'分叉拒绝静默选赢家'内核，新增模型显式声明出口",
    ),
    GateClassification(
        gate="precheck:knowledge_store",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="override",
        script_gate="knowledge_preflight",
        reason="store 健康是可恢复状态，模型可举证",
    ),
    GateClassification(
        gate="verify",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="verify_acknowledge",
        script_gate="",
        reason="核验是证据采集，完成判断归模型",
    ),
    GateClassification(
        gate="barrier",
        category=GATE_CLASS_CONSISTENCY,
        exit_action="release|adopt|override",
        script_gate="",
        reason="屏障归属可由模型接管/释放/举证，非物理不可能",
    ),
    GateClassification(
        gate="port_in_use",
        category=GATE_CLASS_PHYSICAL_IMPOSSIBLE,
        exit_action="",
        script_gate="port_in_use",
        reason="端口独占是物理事实，程序无可替代",
    ),
    GateClassification(
        gate="process_mutex",
        category=GATE_CLASS_PHYSICAL_IMPOSSIBLE,
        exit_action="",
        script_gate="process_mutex",
        reason="同服务进程互斥是物理事实",
    ),
    GateClassification(
        gate="stop_failure",
        category=GATE_CLASS_PHYSICAL_IMPOSSIBLE,
        exit_action="",
        script_gate="stop_failure",
        reason="停止失败后启动会撞端口，物理不可能",
    ),
    GateClassification(
        gate="mirror_isolation",
        category=GATE_CLASS_PHYSICAL_IMPOSSIBLE,
        exit_action="",
        script_gate="mirror_isolation",
        reason="旧主区/镜像端口隔离是红线",
    ),
)

GATE_CLASSIFICATION: dict[str, GateClassification] = {
    entry.gate: entry for entry in _GATE_CLASSIFICATION_ENTRIES
}


def classify_gate(gate: str) -> GateClassification | None:
    """Static class lookup; None for an unregistered gate (caller decides)."""
    return GATE_CLASSIFICATION.get(gate)


def gate_override_allowed(gate: str) -> bool:
    """True only when the gate is consistency-class (non-physical/inherent)."""
    entry = GATE_CLASSIFICATION.get(gate)
    return bool(entry is not None and entry.override_allowed)


def gate_classification_view() -> list[dict[str, str]]:
    """Read-only view for ``status`` (evidence, never a gate)."""
    return [entry.to_dict() for entry in _GATE_CLASSIFICATION_ENTRIES]


@dataclass(frozen=True)
class CompatRetirement:
    """一条兼容层的**可机械观测**退役判据（tasks 8.3 / L18 / AC-17）.

    退役判据必须是可机械计数的事实（审计/log 中可数），不得是主观判断；
    本表只作证据呈现，不新增任何阻断行为（Admission asymmetry）。
    """

    layer: str
    location: str
    purpose: str
    retire_criterion: str
    observable_signal: str

    def to_dict(self) -> dict[str, str]:
        return dataclasses.asdict(self)


COMPAT_RETIREMENT_CRITERIA: tuple[CompatRetirement, ...] = (
    CompatRetirement(
        layer="direct_restart_script",
        location="scripts/restart_mirror.sh",
        purpose="操作员应急通道（非权威，回执标注 authority=direct-non-authoritative）",
        retire_criterion="连续 N 次生命周期变更全部经 service_control 权威入口完成，且无一次直连",
        observable_signal="data/restart-receipt.log 中 authority!=service_control 的条数连续为 0",
    ),
    CompatRetirement(
        layer="control_subprocess_env_version_discipline",
        location="service_control.py:_control_subprocess_env/_control_code_root",
        purpose="防旧控制器执行新 worker（rolling rollback 安全）",
        retire_criterion="worker 与控制器同源（_control_code_root() == desired code_root）成为常态",
        observable_signal="审计中 worker_code_root==desired_code_root 的比例为 100%",
    ),
    CompatRetirement(
        layer="mixed_run_contract_f9",
        location="部署流程",
        purpose="脚本/worker 升级顺序等价",
        retire_criterion="部署工具链全程原子切根（无'脚本先升/worker 先升'窗口）",
        observable_signal="部署审计中不存在 script/worker 版本错配窗口记录",
    ),
    CompatRetirement(
        layer="root_source_four_state_branch",
        location="scripts/restart_mirror.sh:104-150（现 _root_source_check）",
        purpose="环境残留防污染",
        retire_criterion="所有调用点显式注入 LFL_RESTART_*_CONFIRMED=1",
        observable_signal="data/audit/restart_preflight.log 中 code_root_source=same-repo-defer 条数为 0",
    ),
)


def compat_retirement_view() -> list[dict[str, str]]:
    """Read-only view of compat-layer retirement criteria (evidence, never a gate)."""
    return [entry.to_dict() for entry in COMPAT_RETIREMENT_CRITERIA]


def _barrier_services_for_target(target: str) -> tuple[str, ...]:
    """Services whose NEW-run admission a restart target must gate (§8.2).

    all 会换掉共享代码/运行时根，四服务的新运行准入都必须卡住（半新半旧比
    停一下更糟）。四服务物理面/核验面/屏障面已统一为 ``_MANAGED_SERVICES``；
    2026-11-02 曾因核验面与脚本执行面错位导致 all 连续 11 次误判，统一后
    不再存在该错位。
    """
    if target == "all":
        return _MANAGED_SERVICE_NAMES
    return (target,)


class DeploymentGenerationConflictError(RuntimeError):
    """Desired deployment changed since the caller observed it."""


@dataclass(frozen=True)
class ManagedServiceDeployment:
    schema: str
    deployment_id: str
    generation: int
    git_head: str
    code_root: str
    runtime_root: str
    webui_artifact_sha256: str
    # DESIGN-20261107 §3.2（v0.2）：v2 双部署身份。默认值保证 v1 构造/等值/
    # 序列化完全不变；wheel 字段仅在 artifact_kind=wheel_release 时非空。
    artifact_kind: str = _ARTIFACT_KIND_SOURCE
    data_dir: str = ""
    version: str = ""
    wheel_sha256: str = ""
    release_dir: str = ""

    def __post_init__(self) -> None:
        if self.schema not in (_DEPLOYMENT_SCHEMA, _DEPLOYMENT_SCHEMA_V2):
            raise ValueError(f"unsupported deployment schema: {self.schema!r}")
        if not self.deployment_id.strip():
            raise ValueError("deployment_id must be non-empty")
        if not isinstance(self.generation, int) or self.generation < 1:
            raise ValueError("generation must be a positive integer")
        if self.schema == _DEPLOYMENT_SCHEMA:
            # v1：source checkout 单形态（既有磁盘状态零回归）。
            if self.artifact_kind != _ARTIFACT_KIND_SOURCE:
                raise ValueError("v1 deployment is implicitly source_checkout")
            self._validate_source_identity(require_data_dir=False)
            if self.version or self.wheel_sha256 or self.release_dir:
                raise ValueError("v1 deployment must not carry wheel identity fields")
            return
        # v2：双 artifact_kind。
        if self.artifact_kind == _ARTIFACT_KIND_SOURCE:
            self._validate_source_identity(require_data_dir=True)
            if self.version or self.wheel_sha256 or self.release_dir:
                raise ValueError("source_checkout must not carry wheel identity fields")
        elif self.artifact_kind == _ARTIFACT_KIND_WHEEL:
            if self.git_head.strip():
                raise ValueError(
                    "wheel_release must not fabricate git_head; identity is "
                    "version + wheel_sha256 + release_dir"
                )
            if self.code_root.strip():
                raise ValueError("wheel_release has no source code_root")
            if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", self.version):
                raise ValueError(
                    f"wheel_release version must be MAJOR.MINOR.PATCH: {self.version!r}"
                )
            if not re.fullmatch(r"[0-9a-f]{64}", self.wheel_sha256):
                raise ValueError("wheel_sha256 must be sha256 hex")
            for label, raw in (
                ("release_dir", self.release_dir),
                ("runtime_root", self.runtime_root),
                ("data_dir", self.data_dir),
            ):
                path = Path(raw).expanduser()
                if not path.is_absolute():
                    raise ValueError(f"{label} must be absolute")
        else:
            raise ValueError(
                f"unknown artifact_kind: {self.artifact_kind!r} "
                f"(expected source_checkout|wheel_release)"
            )
        if not re.fullmatch(r"[0-9a-f]{64}", self.webui_artifact_sha256):
            raise ValueError("webui_artifact_sha256 must be sha256 hex")

    def _validate_source_identity(self, *, require_data_dir: bool) -> None:
        if not re.fullmatch(r"[0-9a-f]{40}", self.git_head):
            raise ValueError("git_head must be an exact 40-char lowercase SHA")
        for label, raw in (
            [("code_root", self.code_root), ("runtime_root", self.runtime_root)]
            + ([("data_dir", self.data_dir)] if require_data_dir else [])
        ):
            path = Path(raw).expanduser()
            if not path.is_absolute():
                raise ValueError(f"{label} must be absolute")

    def to_dict(self) -> dict[str, Any]:
        if self.schema == _DEPLOYMENT_SCHEMA:
            # v1 序列化保持既有 7 字段（磁盘状态与既有回执零回归）。
            return {
                "schema": self.schema,
                "deployment_id": self.deployment_id,
                "generation": self.generation,
                "git_head": self.git_head,
                "code_root": self.code_root,
                "runtime_root": self.runtime_root,
                "webui_artifact_sha256": self.webui_artifact_sha256,
            }
        if self.artifact_kind == _ARTIFACT_KIND_WHEEL:
            return {
                "schema": self.schema,
                "artifact_kind": self.artifact_kind,
                "deployment_id": self.deployment_id,
                "generation": self.generation,
                "version": self.version,
                "wheel_sha256": self.wheel_sha256,
                "release_dir": self.release_dir,
                "runtime_root": self.runtime_root,
                "data_dir": self.data_dir,
                "webui_artifact_sha256": self.webui_artifact_sha256,
            }
        return {
            "schema": self.schema,
            "artifact_kind": self.artifact_kind,
            "deployment_id": self.deployment_id,
            "generation": self.generation,
            "git_head": self.git_head,
            "code_root": self.code_root,
            "runtime_root": self.runtime_root,
            "data_dir": self.data_dir,
            "webui_artifact_sha256": self.webui_artifact_sha256,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ManagedServiceDeployment:
        schema = str(raw.get("schema", ""))
        if schema not in (_DEPLOYMENT_SCHEMA, _DEPLOYMENT_SCHEMA_V2):
            raise ValueError(f"unsupported deployment schema: {schema!r}")
        keys = frozenset(raw)
        if schema == _DEPLOYMENT_SCHEMA:
            allowed, required = _DEPLOYMENT_FIELDS, _DEPLOYMENT_FIELDS
        else:
            artifact_kind_probe = str(raw.get("artifact_kind", ""))
            allowed = _DEPLOYMENT_V2_FIELDS
            # wheel 与 source 各自的身份字段互斥：另一方键缺席按空解析，
            # 出现即拒绝（防混用/防伪造）。
            if artifact_kind_probe == _ARTIFACT_KIND_WHEEL:
                required = _DEPLOYMENT_V2_FIELDS - {"git_head", "code_root"}
            else:
                required = _DEPLOYMENT_V2_FIELDS - {
                    "version", "wheel_sha256", "release_dir",
                }
        unknown = sorted(keys - allowed)
        missing = sorted(required - keys)
        if unknown:
            raise ValueError(f"deployment unknown fields: {unknown}")
        if missing:
            raise ValueError(f"deployment missing fields: {missing}")
        if schema == _DEPLOYMENT_SCHEMA:
            return cls(
                schema=schema,
                deployment_id=str(raw["deployment_id"]),
                generation=int(raw["generation"]),
                git_head=str(raw["git_head"]),
                code_root=str(raw["code_root"]),
                runtime_root=str(raw["runtime_root"]),
                webui_artifact_sha256=str(raw["webui_artifact_sha256"]),
            )
        artifact_kind = str(raw.get("artifact_kind", ""))
        if artifact_kind == _ARTIFACT_KIND_WHEEL:
            if str(raw.get("git_head", "") or "").strip():
                raise ValueError(
                    "wheel_release must not carry git_head (fabricated identity)"
                )
            if str(raw.get("code_root", "") or "").strip():
                raise ValueError("wheel_release must not carry code_root")
            return cls(
                schema=schema,
                artifact_kind=artifact_kind,
                deployment_id=str(raw["deployment_id"]),
                generation=int(raw["generation"]),
                git_head="",
                code_root="",
                runtime_root=str(raw["runtime_root"]),
                data_dir=str(raw["data_dir"]),
                webui_artifact_sha256=str(raw["webui_artifact_sha256"]),
                version=str(raw["version"]),
                wheel_sha256=str(raw["wheel_sha256"]),
                release_dir=str(raw["release_dir"]),
            )
        for banned, message in (
            ("version", "source_checkout must not carry wheel version"),
            ("wheel_sha256", "source_checkout must not carry wheel_sha256"),
            ("release_dir", "source_checkout must not carry release_dir"),
        ):
            if str(raw.get(banned, "") or "").strip():
                raise ValueError(message)
        return cls(
            schema=schema,
            artifact_kind=artifact_kind,
            deployment_id=str(raw["deployment_id"]),
            generation=int(raw["generation"]),
            git_head=str(raw["git_head"]),
            code_root=str(raw["code_root"]),
            runtime_root=str(raw["runtime_root"]),
            data_dir=str(raw["data_dir"]),
            webui_artifact_sha256=str(raw["webui_artifact_sha256"]),
        )


@dataclass(frozen=True)
class ServiceControlAction:
    schema: str
    action_id: str
    action: Literal["restart"]
    target: Literal["web", "feishu", "wecom", "learning", "all"]
    deployment_id: str
    deployment_generation: int
    requester_session_id: str
    status: Literal[
        "accepted",
        "waiting_for_requester_exit",
        "waiting_for_idle",
        "running",
        "restarted",
        "verify_evidence_ready",
        "starting",
        "succeeded",
        "failed",
    ]
    created_at: str
    updated_at: str
    detail: str = ""
    # --- SPEC lifecycle_agency 可选证据/出口字段（v1 兼容，缺失即空） ---
    # 结构化阶段事实（L4）：not_started/web_stopped/feishu_stopped/learning_stopped/started
    stage_fact: str = ""
    # 完整原因稳定引用（L19）：展示层截断，durable 源经 ref 可回读
    reason_ref: str = ""
    # 模型举证推进记录（JSON 文本；worker 于等待循环读取）
    model_override: str = ""
    # 核验证据与模型裁决（L6/L7：证据 ≠ 裁决）
    verify_evidence: str = ""
    verify_verdict: str = ""
    # 触发来源：restart / update（update 是 publish+restart 的单语义封装）
    origin: str = ""
    # svc_deploy N2：被拒动作的可执行下一步（JSON 数组文本；空 = 未产生）。
    # 结构化、有界、不参与 detail 的 2000/400 截断；模型经 status 自动透出。
    next_step: str = ""
    # EVO-20260924-8266b693 B：failed 动作的"待确认"闭合戳（ISO 时间；空 = 未确认）。
    # v1 兼容：旧 action 文件无此键 → 默认空（未确认）。确认入口
    # verify_acknowledge(verdict=accept) on failed；确认前 failed 动作持续占用
    # pending_actions 投影与开场状态提醒（即使 desired 代已前进/被新动作接管）。
    acknowledged_at: str = ""
    # 生命周期加固（GOAL-20261008-f143e051）：执行 worker pid（0 = 未知/旧记录）。
    # reaper 据此按进程存活判定 waiting 回收，替代纯时间窗。
    worker_pid: int = 0
    # EVO-20261106-fbcfb3e6: 终态后自动复核收敛（false=旧行为零回归）。
    auto_verify: bool = False
    # 自动复核回执（JSON 文本；空=未请求或未到终态）：
    # {"verified_at","desired_generation","verdict","converged","summary"}
    auto_verify_receipt: str = ""
    # Task restart only: immutable Host-derived Lease binding for detached
    # worker-side revalidation. Empty on all legacy/operator actions.
    task_lease_id: str = ""
    task_owner_session_id: str = ""
    task_worktree: str = ""

    def __post_init__(self) -> None:
        if self.schema != _ACTION_SCHEMA:
            raise ValueError(f"unsupported action schema: {self.schema!r}")
        if not self.action_id.strip():
            raise ValueError("action_id must be non-empty")
        if self.action != "restart":
            raise ValueError("P0-A only supports restart")
        if self.target not in _ACTION_TARGETS:
            raise ValueError(f"unsupported target: {self.target}")
        if self.deployment_generation < 1:
            raise ValueError("deployment_generation must be positive")
        if self.status not in _ACTION_STATUSES:
            raise ValueError(f"invalid action status: {self.status}")
        task_fields = (self.task_lease_id, self.task_owner_session_id, self.task_worktree)
        if (any(task_fields) or self.origin == "task-restart") and (
            not all(task_fields)
            or self.origin != "task-restart"
            or self.target == "all"
            or not os.path.isabs(self.task_worktree)
            or os.path.realpath(self.task_worktree) != self.task_worktree
        ):
            raise ValueError("task_service_action_binding_invalid")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ServiceControlAction:
        keys = frozenset(raw)
        unknown = sorted(keys - (_ACTION_FIELDS | _ACTION_OPTIONAL_FIELDS))
        missing = sorted(_ACTION_FIELDS - keys)
        if unknown:
            raise ValueError(f"action unknown fields: {unknown}")
        if missing:
            raise ValueError(f"action missing fields: {missing}")
        return cls(
            schema=str(raw["schema"]),
            action_id=str(raw["action_id"]),
            action=str(raw["action"]),  # type: ignore[arg-type]
            target=str(raw["target"]),  # type: ignore[arg-type]
            deployment_id=str(raw["deployment_id"]),
            deployment_generation=int(raw["deployment_generation"]),
            requester_session_id=str(raw["requester_session_id"]),
            status=str(raw["status"]),  # type: ignore[arg-type]
            created_at=str(raw["created_at"]),
            updated_at=str(raw["updated_at"]),
            detail=str(raw["detail"]),
            stage_fact=str(raw.get("stage_fact") or ""),
            reason_ref=str(raw.get("reason_ref") or ""),
            model_override=str(raw.get("model_override") or ""),
            verify_evidence=str(raw.get("verify_evidence") or ""),
            verify_verdict=str(raw.get("verify_verdict") or ""),
            origin=str(raw.get("origin") or ""),
            next_step=str(raw.get("next_step") or ""),
            acknowledged_at=str(raw.get("acknowledged_at") or ""),
            worker_pid=int(raw.get("worker_pid") or 0),
            auto_verify=bool(raw.get("auto_verify") or False),
            auto_verify_receipt=str(raw.get("auto_verify_receipt") or ""),
            task_lease_id=str(raw.get("task_lease_id") or ""),
            task_owner_session_id=str(raw.get("task_owner_session_id") or ""),
            task_worktree=str(raw.get("task_worktree") or ""),
        )


@dataclass(frozen=True)
class ManagedServiceGuardDecision:
    blocked: bool
    reason: str
    services: tuple[str, ...] = ()


@dataclass(frozen=True)
class RestartPlan:
    argv: tuple[str, ...]
    cwd: str
    env: dict[str, str]


def _local_now() -> str:
    return system_local_now().isoformat()


# ---- DRC T2 写路径（service_control_state partial → conform，2026-10-08）----
# 复用 ScheduleStore durability contract（scheduler._commit_state 两阶段语义；
# DESIGN-20261007-durable-run-contract §4 契约红线 1：T2 覆写禁止裸 write_text、
# 禁止 fail-open 吞写失败）：
#   replace 前（确定性区）：tmp O_EXCL → write → flush → file fsync → os.replace，
#     整 payload 可有界重试；任何失败清理 tmp，主状态保持旧全文；
#   replace 后（durability fence 区）：只重试 directory fsync，绝不再次
#     rewrite/rename 同一 semantic mutation。
# 耗尽分型：
#   replace 前失败 → ServiceControlPersistError（outcome=definitely_not_committed）；
#   replace 后目录 fsync 耗尽 → ServiceControlCommitUncertainError
#     （outcome=commit_outcome_uncertain，expected_sha256 + 持锁逐字 readback 的
#     visible_state）；调用方禁止把 uncertain 解释成"肯定没写"后盲重放。
# 调用约定：两个调用点（compare_and_swap / _write_action_unlocked）均持
# ManagedServiceDeploymentStore.lease，readback 因此是单写者视野下的核对。
_STATE_PERSIST_ATTEMPTS = 3
_STATE_PERSIST_RETRY_DELAY_S = 0.05


class ServiceControlPersistError(OSError):
    """service-control 状态确定未提交（replace 前失败/目录不可用）。"""

    outcome = "definitely_not_committed"


class ServiceControlCommitUncertainError(ServiceControlPersistError):
    """replace 已生效但 directory fsync 耗尽；禁止盲重放语义 mutation。"""

    outcome = "commit_outcome_uncertain"

    def __init__(
        self,
        *,
        path: Path,
        expected_sha256: str,
        visible_state: str,
        cause: OSError,
    ) -> None:
        super().__init__(f"service-control 状态 replace 已生效但 durability 未确认: {cause}")
        self.path = str(path)
        self.expected_sha256 = str(expected_sha256)
        self.visible_state = str(visible_state)
        self.cause = cause

    def __str__(self) -> str:
        base = super().__str__()
        return (
            f"{base}; outcome={self.outcome}; visible_state={self.visible_state}; "
            f"expected_sha256={self.expected_sha256}"
        )


def _write_temp_exclusive(temp: Path, text: str) -> None:
    """独占创建 tmp 并完整写入 + file fsync（半写只污染 tmp，不碰主状态）。"""
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())


def _fsync_directory(directory: Path) -> None:
    """目录 fsync：让 rename 本身在掉电后可见（对齐 scheduler._fsync_directory）。"""
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _payload_visible_state(path: Path, payload: str) -> str:
    """持 state lease 时核当前文件是否逐字等于 intended payload."""
    try:
        current = path.read_text(encoding="utf-8")
    except OSError:
        return "unreadable"
    return "matches" if current == payload else "mismatch"


def _atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    """T2 原子覆写：tmp+file fsync+replace+目录 fsync；失败分型显式抛出。

    调用方必须已持 ``ManagedServiceDeploymentStore.lease``（单写者）。
    """
    payload = json.dumps(dict(value), ensure_ascii=False, indent=2) + "\n"
    payload_sha256 = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ServiceControlPersistError(f"service-control 状态目录不可用: {exc}") from exc

    last: OSError = OSError("service-control state persist: no attempt recorded")
    for attempt in range(1, _STATE_PERSIST_ATTEMPTS + 1):
        if attempt > 1:
            time.sleep(_STATE_PERSIST_RETRY_DELAY_S * (attempt - 1))
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        try:
            _write_temp_exclusive(tmp, payload)
            os.replace(tmp, path)
            break
        except OSError as exc:
            last = exc
            logger.warning(
                "service-control 状态 replace 前写失败（attempt %s/%s）: %s",
                attempt,
                _STATE_PERSIST_ATTEMPTS,
                exc,
            )
        finally:
            tmp.unlink(missing_ok=True)
    else:
        logger.error(
            "service-control 状态确定未提交（replace 前重试 %s 次耗尽）: %s",
            _STATE_PERSIST_ATTEMPTS,
            last,
        )
        raise ServiceControlPersistError(
            f"service-control 状态确定未提交（replace 前重试 {_STATE_PERSIST_ATTEMPTS} 次后放弃）: {last}"
        ) from last

    last_dir: OSError = OSError("service-control directory fsync: no attempt recorded")
    for attempt in range(1, _STATE_PERSIST_ATTEMPTS + 1):
        if attempt > 1:
            time.sleep(_STATE_PERSIST_RETRY_DELAY_S * (attempt - 1))
        try:
            _fsync_directory(path.parent)
            return
        except OSError as exc:
            last_dir = exc
            logger.warning(
                "service-control 状态 replace 后目录 fsync 失败（attempt %s/%s）: %s",
                attempt,
                _STATE_PERSIST_ATTEMPTS,
                exc,
            )
    visible_state = _payload_visible_state(path, payload)
    logger.error(
        "service-control 状态 commit outcome uncertain：replace 已发生但目录 fsync 重试耗尽；"
        "visible_state=%s expected_sha256=%s",
        visible_state,
        payload_sha256,
    )
    raise ServiceControlCommitUncertainError(
        path=path,
        expected_sha256=payload_sha256,
        visible_state=visible_state,
        cause=last_dir,
    ) from last_dir


class EvidenceRef:
    """L19: durable exact-source store for long reasons.

    先落完整源，再给展示层一个稳定引用（内容寻址 `reason:<sha256>`）；展示
    层的 `[:N]` 截断只影响回执片段，模型可经 ref 回读完整内容（对齐
    DEVELOPMENT_REPAIR_SAFETY Q1/Q2）。禁止把凭证/绝对私有路径的*引用*写入
    公开产物——引用本身只是内容哈希。
    """

    def __init__(self, data_dir: str | os.PathLike[str]) -> None:
        self._root = Path(data_dir).expanduser() / "audit" / "reasons"

    def write_full(self, reason: str) -> str:
        blob = str(reason or "")
        digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
        target = self._root / f"{digest}.txt"
        if not target.is_file():
            self._root.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f".{digest}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
            tmp.write_text(blob, encoding="utf-8")
            tmp.replace(target)
        return f"reason:{digest}"

    def resolve(self, ref: str) -> str | None:
        token = str(ref or "")
        if not token.startswith("reason:"):
            return None
        digest = token[len("reason:") :]
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            return None
        try:
            return (self._root / f"{digest}.txt").read_text(encoding="utf-8")
        except OSError:
            return None


def _durable_detail(store: ManagedServiceDeploymentStore, detail: str) -> tuple[str, str]:
    """L19: 先写完整源并返回稳定 ref，再返回展示片段。

    "仅存截断片段而声称原因已记录"被显式禁止（spec 4.4-2）：只要 detail 非空，
    完整内容必落 durable 源，片段与完整源可经 ``reason_ref`` 区分。
    """
    full = str(detail or "")
    if not full:
        return "", ""
    return full[:2000], store.evidence.write_full(full)


_PRE_RESTART_STATUSES = frozenset({
    "accepted", "waiting_for_requester_exit", "waiting_for_idle",
})


def _transition_detail(
    store: ManagedServiceDeploymentStore,
    action: ServiceControlAction,
    status: str,
    detail: str,
) -> tuple[str, str]:
    """Keep a zero-side-effect failure durable even if the reason store is denied.

    The action record itself is an atomic durable source. On this narrow
    recovery path retain the entire reason inline, never a truncated reason
    or a stale/pretended EvidenceRef. Physical-restart transitions retain
    the existing evidence requirement.
    """
    if not detail:
        return "", action.reason_ref
    try:
        return _durable_detail(store, detail)
    except OSError:
        if status != "failed" or action.status not in _PRE_RESTART_STATUSES:
            raise
        logger.warning(
            "reason store unavailable for pre-restart failure %s; "
            "retaining complete reason in durable action",
            action.action_id, exc_info=True,
        )
        return str(detail), ""


# --------------------------------------------------------------------------
# svc_deploy N2：问题类 → 可执行下一步（单点映射，纯函数零 IO）
#
# 目的：把"被拒之后怎么走"写进模型/操作者实际拿到的回执。映射输入是**结构化
# 类别**（BindingProblemKind），**禁止**解析 detail 文本/正则/相似度猜测（对齐
# DEVELOPMENT_REPAIR_SAFETY Q5）。新增问题类 = 枚举加一项 + 本表加一行，不必
# 扩启发式白名单。
# --------------------------------------------------------------------------


class BindingProblemKind:
    """封闭枚举：source binding 核验的 8 类问题（字面值即持久化/断言口径）。"""

    CODE_ROOT_MISMATCH = "code_root_mismatch"
    RUNTIME_ROOT_MISMATCH = "runtime_root_mismatch"
    GIT_HEAD_UNAVAILABLE = "git_head_unavailable"
    GIT_HEAD_MISMATCH = "git_head_mismatch"
    TRACKED_WORKTREE_DIRTY = "tracked_worktree_dirty"
    GIT_STATUS_UNAVAILABLE = "git_status_unavailable"
    WEBUI_ARTIFACT_UNAVAILABLE = "webui_artifact_unavailable"
    WEBUI_ARTIFACT_MISMATCH = "webui_artifact_mismatch"

    ALL = frozenset(
        {
            CODE_ROOT_MISMATCH,
            RUNTIME_ROOT_MISMATCH,
            GIT_HEAD_UNAVAILABLE,
            GIT_HEAD_MISMATCH,
            TRACKED_WORKTREE_DIRTY,
            GIT_STATUS_UNAVAILABLE,
            WEBUI_ARTIFACT_UNAVAILABLE,
            WEBUI_ARTIFACT_MISMATCH,
        }
    )


class WheelBindingProblemKind:
    """wheel_release 绑定核验类别（DESIGN-20261107 §3.2）。

    与 source 的 :class:`BindingProblemKind` 8 类是**并列的两个域**（双部署
    身份互不混用）：source 枚举保持封闭 8 类契约不变；wheel 三类只出现在
    wheel deployment 的绑定核验里。RUNTIME_ROOT_MISMATCH / WEBUI_* 直接
    复用 source 域字面值（同一物理事实，同一类别）。
    """

    WHEEL_RELEASE_MISSING = "wheel_release_missing"
    WHEEL_SHA256_MISMATCH = "wheel_sha256_mismatch"
    ACTIVE_POINTER_MISMATCH = "active_pointer_mismatch"

    ALL = frozenset(
        {
            WHEEL_RELEASE_MISSING,
            WHEEL_SHA256_MISMATCH,
            ACTIVE_POINTER_MISMATCH,
        }
    )


class DeploymentBindingError(ValueError):
    """binding 核验失败的结构化异常（svc_deploy CT-2/3：消除消费方文本猜测）。

    消息文本与既有 ``ValueError`` 逐字一致；``kind`` 由产出方在抛出点一次性
    声明（取值 ∈ ``BindingProblemKind.ALL`` 字面值），消费方直读。
    """

    def __init__(self, message: str, *, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


# CAS 类冲突（非 binding 核验）复用同一映射表。
NEXT_STEP_KIND_GENERATION_CONFLICT = "generation_conflict"


@dataclass(frozen=True)
class BindingProblem:
    """一条 binding 问题：结构化类别 + 既有原文（逐字）+ 取值。

    ``text`` 与既有 ``verify_deployment_binding`` 的 problem 原文逐字一致，
    因此改由结构化事实源派生后，``verify_deployment_binding`` 的返回值不变。
    """

    kind: str
    text: str
    desired: str = ""
    actual: str = ""


@dataclass(frozen=True)
class NextStep:
    """一条指向既有可调用入口的下一步（事实型，不含完成裁决）。"""

    problem_kind: str
    exit_action: str
    argv_hint: str
    note: str


# argv_hint 只含参数名与占位符，不落真实绝对路径（INV-7）。
_NEXT_STEP_PUBLISH_ARGV_HINT = (
    "--code-root <code_root> --runtime-root <runtime_root> --data-dir <data_dir>"
)
_NEXT_STEP_KEYS = ("problem_kind", "exit_action", "argv_hint", "note")

# 单点映射表（顺序 = 输出顺序的声明优先级；deterministic、零 IO）。
_NEXT_STEP_BY_KIND: Mapping[str, NextStep] = {
    BindingProblemKind.GIT_HEAD_MISMATCH: NextStep(
        problem_kind=BindingProblemKind.GIT_HEAD_MISMATCH,
        exit_action="publish",
        argv_hint=_NEXT_STEP_PUBLISH_ARGV_HINT,
        note="desired 记录需推进到 code_root 当前 HEAD 后再 restart（走 publish/update）",
    ),
    BindingProblemKind.CODE_ROOT_MISMATCH: NextStep(
        problem_kind=BindingProblemKind.CODE_ROOT_MISMATCH,
        exit_action="publish",
        argv_hint=_NEXT_STEP_PUBLISH_ARGV_HINT,
        note="以 desired 记录的 code_root 规范路径重新 publish，再 restart",
    ),
    BindingProblemKind.RUNTIME_ROOT_MISMATCH: NextStep(
        problem_kind=BindingProblemKind.RUNTIME_ROOT_MISMATCH,
        exit_action="publish",
        argv_hint=_NEXT_STEP_PUBLISH_ARGV_HINT,
        note="以 desired 记录的 runtime_root 规范路径重新 publish，再 restart",
    ),
    BindingProblemKind.WEBUI_ARTIFACT_MISMATCH: NextStep(
        problem_kind=BindingProblemKind.WEBUI_ARTIFACT_MISMATCH,
        exit_action="publish",
        argv_hint=_NEXT_STEP_PUBLISH_ARGV_HINT,
        note="需先重建 webui/dist 产物后再 publish（程序不自动构建）",
    ),
    BindingProblemKind.WEBUI_ARTIFACT_UNAVAILABLE: NextStep(
        problem_kind=BindingProblemKind.WEBUI_ARTIFACT_UNAVAILABLE,
        exit_action="publish",
        argv_hint=_NEXT_STEP_PUBLISH_ARGV_HINT,
        note="webui/dist 缺失，需先构建产物后再 publish（程序不自动构建）",
    ),
    BindingProblemKind.TRACKED_WORKTREE_DIRTY: NextStep(
        problem_kind=BindingProblemKind.TRACKED_WORKTREE_DIRTY,
        exit_action="",
        argv_hint="",
        note="需先由操作者提交或还原 tracked 改动；程序不 stash/commit/checkout",
    ),
    BindingProblemKind.GIT_HEAD_UNAVAILABLE: NextStep(
        problem_kind=BindingProblemKind.GIT_HEAD_UNAVAILABLE,
        exit_action="",
        argv_hint="",
        note="git 不可用或非 worktree，非 service_control 可修复，无预设下一步",
    ),
    BindingProblemKind.GIT_STATUS_UNAVAILABLE: NextStep(
        problem_kind=BindingProblemKind.GIT_STATUS_UNAVAILABLE,
        exit_action="",
        argv_hint="",
        note="git status 不可用，非 service_control 可修复，无预设下一步",
    ),
    # DESIGN-20261107 §3.2：wheel_release 三类（独立于 source 8 类封闭枚举）。
    # 修复路径是重跑官方安装器（release 完整性由安装器产物保证），不是 git 操作。
    WheelBindingProblemKind.WHEEL_RELEASE_MISSING: NextStep(
        problem_kind=WheelBindingProblemKind.WHEEL_RELEASE_MISSING,
        exit_action="",
        argv_hint="--lfl-home <LFL_HOME>",
        note="release 目录或 wheel 文件缺失：重跑官方 Linux 安装器修复该版本，程序不自动重装",
    ),
    WheelBindingProblemKind.WHEEL_SHA256_MISMATCH: NextStep(
        problem_kind=WheelBindingProblemKind.WHEEL_SHA256_MISMATCH,
        exit_action="",
        argv_hint="--lfl-home <LFL_HOME>",
        note="release wheel 字节与清单不符：重跑官方 Linux 安装器（拒绝不同字节覆盖属预期防篡改）",
    ),
    WheelBindingProblemKind.ACTIVE_POINTER_MISMATCH: NextStep(
        problem_kind=WheelBindingProblemKind.ACTIVE_POINTER_MISMATCH,
        exit_action="",
        argv_hint="--lfl-home <LFL_HOME>",
        note="活动指针与 desired 版本不一致：确认目标版本后经安装器/回滚入口切换，程序不猜指针",
    ),
    NEXT_STEP_KIND_GENERATION_CONFLICT: NextStep(
        problem_kind=NEXT_STEP_KIND_GENERATION_CONFLICT,
        exit_action="publish",
        argv_hint=_NEXT_STEP_PUBLISH_ARGV_HINT,
        note="以回执给出的 current 代重试（不自动重试）",
    ),
}

_NEXT_STEP_UNREGISTERED_NOTE = "no_preset_next_step"


def binding_next_steps(
    problems: Sequence[BindingProblem] | Sequence[str],
) -> tuple[NextStep, ...]:
    """问题类集合 → 下一步元组（按声明顺序去重，同输入同输出）。

    ``problems`` 既可传 ``BindingProblem`` 序列，也可传类别字面值序列。
    未登记类别输出显式 ``no_preset_next_step``（不猜、不丢原文）。
    """
    kinds: list[str] = []
    for problem in problems:
        kind = problem.kind if isinstance(problem, BindingProblem) else str(problem)
        if kind and kind not in kinds:
            kinds.append(kind)
    steps = [_NEXT_STEP_BY_KIND[kind] for kind in _NEXT_STEP_BY_KIND if kind in kinds]
    for kind in kinds:
        if kind not in _NEXT_STEP_BY_KIND:
            steps.append(
                NextStep(
                    problem_kind=kind,
                    exit_action="",
                    argv_hint="",
                    note=_NEXT_STEP_UNREGISTERED_NOTE,
                )
            )
    return tuple(steps)


def encode_next_steps(steps: Sequence[NextStep]) -> str:
    """NextStep 序列 → JSON 数组文本（空输入 → ``""``，确定性排序）。"""
    items = [dataclasses.asdict(step) for step in steps]
    if not items:
        return ""
    return json.dumps(items, ensure_ascii=False, sort_keys=True)


def decode_next_steps(raw: str) -> list[dict[str, str]]:
    """JSON 数组文本 → 展示数组；损坏/非数组/元素非 dict → ``[]``（诚实降级）。"""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            return []
        out.append({key: str(item.get(key) or "") for key in _NEXT_STEP_KEYS})
    return out


def _next_steps_view(kinds: Sequence[str]) -> list[dict[str, str]]:
    """类别集合 → 展示用 next_step 数组（单点映射 + 编解码，纯函数零 IO）。"""
    return decode_next_steps(encode_next_steps(binding_next_steps(kinds)))


class ManagedServiceDeploymentStore:
    """Closed-schema desired deployment + durable action receipts.

    ``service-control.lock`` is a cross-process mechanical lease.  It serializes
    desired-state CAS and action acceptance; observing a PID never grants this lease.
    """

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.runtime_dir = self.data_dir / "runtime"
        self.path = self.runtime_dir / "managed_service_deployment.json"
        self.lock_path = self.runtime_dir / "service-control-state.lock"
        self.lifecycle_lock_path = self.runtime_dir / "service-control.lock"
        self.actions_dir = self.runtime_dir / "service-control-actions"
        # §8.2 准入屏障：受理即建立、终态按服务粒度释放；同 data_dir 下
        # 与 actions 目录并列，所有进程（web/feishu/调度/CLI）读同一路径。
        self.barriers = AdmissionBarrierRegistry(self.data_dir)
        # L19: 完整原因稳定引用（展示层截断，durable 源可回读）。
        self.evidence = EvidenceRef(self.data_dir)

    @contextmanager
    def lease(self) -> Iterator[None]:
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+", encoding="utf-8") as handle:
            try:
                import fcntl
            except ImportError as exc:  # pragma: no cover - production/CI are POSIX
                raise RuntimeError("service control requires POSIX fcntl locking") from exc
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def lifecycle_lease(self) -> Iterator[None]:
        """Serialize physical lifecycle execution against desired deployment publish."""
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        with self.lifecycle_lock_path.open("a+", encoding="utf-8") as handle:
            try:
                import fcntl
            except ImportError as exc:  # pragma: no cover - production/CI are POSIX
                raise RuntimeError("service control requires POSIX fcntl locking") from exc
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _read_unlocked(self) -> ManagedServiceDeployment | None:
        if not self.path.is_file():
            return None
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("managed service deployment must be a JSON object")
        return ManagedServiceDeployment.from_dict(raw)

    def read(self) -> ManagedServiceDeployment | None:
        # Readers never take the state lease: every write is an atomic
        # same-directory tmp+file fsync+rename (_atomic_json, DRC T2), so a
        # reader observes the previous snapshot, the new snapshot, or no file
        # at all.
        # Observing missing state must stay physically read-only: no
        # directory/lock-file creation and no exclusive flock on the
        # read path (status/show/verify observations included).
        return self._read_unlocked()

    def compare_and_swap(
        self,
        deployment: ManagedServiceDeployment,
        *,
        expected_generation: int,
    ) -> None:
        if expected_generation < 0:
            raise ValueError("expected_generation must be >= 0")
        # Publishing a new desired deployment must not race a physical restart.
        # Lock order is always lifecycle -> state.
        with self.lifecycle_lease(), self.lease():
            current = self._read_unlocked()
            current_generation = current.generation if current is not None else 0
            if current_generation != expected_generation:
                raise DeploymentGenerationConflictError(
                    f"deployment generation changed: expected={expected_generation} current={current_generation}"
                )
            if deployment.generation != expected_generation + 1:
                raise ValueError(
                    "next deployment generation must equal expected_generation + 1 "
                    f"(next={deployment.generation}, expected={expected_generation})"
                )
            _atomic_json(self.path, deployment.to_dict())

    def action_path(self, action_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", action_id):
            raise ValueError("invalid action_id")
        return self.actions_dir / f"{action_id}.json"

    def read_action(self, action_id: str) -> ServiceControlAction | None:
        path = self.action_path(action_id)
        if not path.is_file():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("service control action must be a JSON object")
        return ServiceControlAction.from_dict(raw)

    def _write_action_unlocked(self, action: ServiceControlAction) -> None:
        """Persist one action transition and reconcile post-replace uncertainty.

        `_atomic_json` deliberately surfaces directory-fsync exhaustion as
        `ServiceControlCommitUncertainError` even when the intended bytes are
        already visible. Action transitions have ordered post-write effects
        (barrier establish/release, terminal-event emission), so propagating a
        `visible_state=matches` uncertainty here would split the control
        state: the action file advances but its post-write effect is skipped.

        While holding the state lease, exact readback of the same action is a
        sufficient mechanical reconcile signal to continue those effects
        without rewriting/replaying the semantic transition. Any mismatch or
        unreadable state remains fail-closed.
        """
        path = self.action_path(action.action_id)
        try:
            _atomic_json(path, action.to_dict())
            return
        except ServiceControlCommitUncertainError as exc:
            if exc.visible_state != "matches":
                raise
            try:
                current = self.read_action(action.action_id)
            except (OSError, ValueError) as readback_exc:
                raise exc from readback_exc
            if current != action:
                raise exc
            logger.warning(
                "service-control action durability 未确认但 exact readback matches；"
                "按当前 action 状态继续后置 transition effects: action_id=%s status=%s",
                action.action_id,
                action.status,
            )

    def record_worker_pid(self, action_id: str, pid: int) -> None:
        """生命周期加固（GOAL-20261008-f143e051）：盖章执行 worker pid。

        幂等：pid 未变则不写（避免无谓 bump updated_at 重置 reaper 时窗）。
        仅写 pid 与 updated_at，不改 status/detail——与 update_action 的
        状态迁移/屏障释放/终态事件语义完全隔离。
        """
        with self.lease():
            action = self.read_action(action_id)
            if action is None or action.worker_pid == pid:
                return
            self._write_action_unlocked(
                dataclasses.replace(action, worker_pid=pid, updated_at=_local_now())
            )

    def _reap_stale_waiting_actions_unlocked(
        self, *, action_id: str | None = None, confirmed_dead_only: bool = False,
    ) -> None:
        """Fail waiting actions whose detached worker died; defense in depth.

        生命周期加固（GOAL-20261008-f143e051）：优先按 worker_pid 存活判定——
        pid 已死且超过宽限即回收（秒级解锁屏障）；无 pid 的旧 action 或 pid
        复用等无法确认的场景回退原 2100s 时间窗。
        accepted 覆盖（2026-10-14 终审）：accepted 与 waiting 同属零副作用
        态，一并纳入回收——pid 死同快路径；无 pid 孤儿按
        _STALE_ACCEPTED_NO_PID_GRACE_S 宽限回收（spawn→入口死亡窗口）。
        """
        now_ts = system_local_now().timestamp()
        stale_before = now_ts - (
            _REQUESTER_EXIT_TIMEOUT_S + _IDLE_TIMEOUT_S + _STALE_WAITING_MARGIN_S
        )
        pid_grace_before = now_ts - _STALE_PID_GRACE_S
        accepted_no_pid_before = now_ts - _STALE_ACCEPTED_NO_PID_GRACE_S
        paths = (
            [self.action_path(action_id)] if action_id is not None
            else sorted(self.actions_dir.glob("*.json"))
        )
        for path in paths:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                action = ServiceControlAction.from_dict(raw)
            except (OSError, ValueError):
                continue
            if action.status not in _PRE_RESTART_STATUSES:
                continue
            try:
                updated_ts = datetime.fromisoformat(action.updated_at).timestamp()
            except ValueError:
                updated_ts = 0.0
            reap_detail = ""
            if (
                action.worker_pid > 0
                and updated_ts < pid_grace_before
                and _pid_dead(action.worker_pid)
            ):
                reap_detail = (
                    f"stale waiting state reaped: worker pid {action.worker_pid} dead"
                )
            elif confirmed_dead_only:
                continue
            elif (
                action.status == "accepted"
                and action.worker_pid == 0
                and updated_ts < accepted_no_pid_before
            ):
                # accepted 无 pid：worker 在 spawn→入口盖章间死亡（kill-9/OOM）
                # 或极慢启动。盖章在入口第一步，正常秒级完成；超宽限仍无 pid
                # 判定孤儿回收。误杀面（慢启动 worker 事后恢复）由等待循环
                # 入口守卫兜住：终态即零续写退出。
                reap_detail = (
                    "stale accepted state reaped: worker never stamped pid; "
                    "presumed dead (spawn→entry window)"
                )
            elif updated_ts < stale_before:
                reap_detail = "stale waiting state reaped: detached worker presumed dead"
            if not reap_detail:
                continue
            updated = dataclasses.replace(
                action,
                status="failed",
                updated_at=_local_now(),
                detail=reap_detail,
                reason_ref="",
                stage_fact="not_started",
            )
            self._write_action_unlocked(updated)
            # waiting 态未开始任何副作用：屏障随终态释放（§8.3）。
            for service in _barrier_services_for_target(action.target):
                self.barriers.release(service, operation_id=action.action_id)
            _emit_terminal_event(self, updated)

    def reap_dead_waiting_action(self, action_id: str) -> None:
        """Reconcile only this action, only on confirmed worker death.

        Used by the release coordinator while awaiting its receipt. No age-only
        override and no reaping of a potentially side-effecting running action.
        """
        with self.lease():
            self._reap_stale_waiting_actions_unlocked(
                action_id=action_id, confirmed_dead_only=True,
            )

    def update_action(
        self,
        action_id: str,
        *,
        status: Literal[
            "accepted",
            "waiting_for_requester_exit",
            "waiting_for_idle",
            "running",
            "restarted",
            "verify_evidence_ready",
            "starting",
            "succeeded",
            "failed",
        ],
        detail: str = "",
        stage_fact: str | None = None,
        verify_evidence: str | None = None,
        verify_verdict: str | None = None,
        model_override: str | None = None,
        origin: str | None = None,
        next_step: str | None = None,
        acknowledged_at: str | None = None,
        auto_verify_receipt: str | None = None,
        expected_action: ServiceControlAction | None = None,
    ) -> ServiceControlAction:
        with self.lease():
            action = self.read_action(action_id)
            if action is None:
                raise FileNotFoundError(action_id)
            if expected_action is not None and action != expected_action:
                raise DeploymentGenerationConflictError("action changed during reconciliation")
            detail_text, reason_ref = _transition_detail(self, action, status, detail)
            updated = dataclasses.replace(
                action,
                status=status,
                updated_at=_local_now(),
                detail=detail_text,
                reason_ref=reason_ref,
                stage_fact=action.stage_fact if stage_fact is None else stage_fact,
                verify_evidence=(
                    action.verify_evidence if verify_evidence is None else verify_evidence
                ),
                verify_verdict=(
                    action.verify_verdict if verify_verdict is None else verify_verdict
                ),
                model_override=(
                    action.model_override if model_override is None else model_override
                ),
                origin=action.origin if origin is None else origin,
                next_step=action.next_step if next_step is None else next_step,
                acknowledged_at=(
                    action.acknowledged_at if acknowledged_at is None else acknowledged_at
                ),
                auto_verify_receipt=(
                    action.auto_verify_receipt
                    if auto_verify_receipt is None
                    else auto_verify_receipt
                ),
            )
            self._write_action_unlocked(updated)
            _release_barriers_for_transition(
                self,
                previous=action,
                updated=updated,
            )
            _emit_terminal_event(self, updated)
            return updated

    def accept_restart(
        self,
        *,
        target: str,
        expected_generation: int,
        requester_session_id: str,
        origin: str = "",
        auto_verify: bool = False,
        task_lease_id: str = "",
        task_owner_session_id: str = "",
        task_worktree: str = "",
    ) -> ServiceControlAction:
        if target not in _ACTION_TARGETS:
            raise ValueError(f"unsupported restart target: {target}")
        with self.lease():
            deployment = self._read_unlocked()
            if deployment is None:
                raise DeploymentGenerationConflictError("managed service deployment is not published")
            if deployment.generation != expected_generation:
                raise DeploymentGenerationConflictError(
                    f"deployment generation changed: expected={expected_generation} "
                    f"current={deployment.generation}"
                )
            self._reap_stale_waiting_actions_unlocked()
            # 失效屏障自动解除（Owner 2026-12-16 00:45 步骤3）：waiting reaper
            # 之外的三类死窗——rc!=0 fail-closed keep（终态 failed）、rc==3
            # starting 残留、worker 死于 running 态——由
            # reap_orphaned_service_barriers 在权威核验链（同 operation /
            # 真实目标代 / 身份健康 / 无在途副作用）全过后自动解除；任一环
            # 不满足 fail-closed keep，不改 action 状态（failed 不冒充成功）。
            reap_orphaned_service_barriers(self)
            now = _local_now()
            action = ServiceControlAction(
                schema=_ACTION_SCHEMA,
                action_id=f"svc-{uuid.uuid4().hex}",
                action="restart",
                target=target,  # type: ignore[arg-type]
                deployment_id=deployment.deployment_id,
                deployment_generation=deployment.generation,
                requester_session_id=str(requester_session_id or ""),
                status="accepted",
                created_at=now,
                updated_at=now,
                detail="",
                # svc_deploy 5.3：审计可区分动作来源（update = publish+restart 单语义）。
                origin=origin,
                auto_verify=bool(auto_verify),
                task_lease_id=task_lease_id,
                task_owner_session_id=task_owner_session_id,
                task_worktree=task_worktree,
            )
            self._write_action_unlocked(action)
            # §8.2-4：受理与屏障建立原子化——屏障建立失败时受理一并失败，
            # 把受理记录改写为 failed（可审计），不留"已受理但无屏障"的操作。
            established: list[str] = []
            adopted: list[str] = []
            conflict: BarrierConflictError | None = None

            def _rollback_claimed() -> None:
                for service in established + adopted:
                    self.barriers.release(service, operation_id=action.action_id)

            try:
                for service in _barrier_services_for_target(target):
                    try:
                        self.barriers.establish(
                            service,
                            operation_id=action.action_id,
                            reason="restart",
                        )
                        established.append(service)
                        continue
                    except BarrierConflictError as exc:
                        # S4b（§8.3 承诺的"后续操作接管"机制化）：owner 动作
                        # 已终态（failed/succeeded）→ 新动作接管屏障（无准入
                        # 窗口、留审计）；owner 非终态/未知/corrupt → 维持
                        # fail-closed，恢复路径仍是操作员覆盖 CLI。
                        current = self.barriers.blocked(service)
                        owner_id = (
                            current.operation_id
                            if current is not None and not current.corrupt
                            else ""
                        )
                        owner_action: ServiceControlAction | None = None
                        if owner_id:
                            try:
                                owner_action = self.read_action(owner_id)
                            except (OSError, ValueError):
                                owner_action = None
                        if (
                            owner_action is not None
                            and owner_action.status in {"failed", "succeeded"}
                            and self.barriers.adopt(
                                service,
                                operation_id=action.action_id,
                                previous_owner=owner_id,
                            )
                        ):
                            adopted.append(service)
                            continue
                        conflict = exc
                        break
            except OSError as exc:
                _rollback_claimed()
                self._write_action_unlocked(
                    dataclasses.replace(
                        action,
                        status="failed",
                        updated_at=_local_now(),
                        detail=f"admission barrier establishment failed, acceptance rejected: {exc}",
                    )
                )
                raise RuntimeError(
                    f"admission barrier establishment failed, acceptance rejected: {exc}"
                ) from exc
            if conflict is not None:
                _rollback_claimed()
                self._write_action_unlocked(
                    dataclasses.replace(
                        action,
                        status="failed",
                        updated_at=_local_now(),
                        detail=f"admission barrier conflict, acceptance rejected: {conflict}",
                    )
                )
                raise DeploymentGenerationConflictError(
                    f"admission barrier conflict, acceptance rejected: {conflict}"
                ) from conflict
            return action


def _read_process_command(pid: int) -> str:
    try:
        proc = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _service_command_matches(service: str, command: str) -> bool:
    if not command:
        return False
    return (
        f"llm_loop.runtime.launch {service}" in command
        or f"-m llm_loop.{service}" in command
    )


def _shell_segments(command: str) -> list[str]:
    return [segment.strip() for segment in re.split(r"&&|\|\||;|\|", command) if segment.strip()]


def _kill_signal_is_probe(tokens: list[str]) -> bool:
    # ``kill -0 PID`` / ``kill -s 0 PID`` are liveness observations, not mutation.
    if "-0" in tokens:
        return True
    for idx, token in enumerate(tokens[:-1]):
        if token in {"-s", "--signal"} and tokens[idx + 1] == "0":
            return True
    return False


def _deployment_kind(deployment: Any) -> str:
    """artifact_kind 的容错读取：真实 dataclass 恒有该字段；测试侧以
    SimpleNamespace 构造的 v1 假对象无字段——按未声明（source）处理，
    不让观测代码因属性缺失崩溃（R9 红数对账 2026-11-07）。"""
    return str(getattr(deployment, "artifact_kind", "") or "") or _ARTIFACT_KIND_SOURCE


def _pid_alive(pid: int) -> bool:
    """Signal-0 liveness probe (observation only; never mutates the process)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        # EPERM = 进程存在但属主不同（macOS 上 pid 1/系统服务即此情形）。
        return True
    except OSError:
        return False
    return True


def _manifest_release_version(raw: Mapping[str, Any]) -> str:
    """§3.2 wheel 身份比对键的单一实现源：manifest build_identity.release_version.

    compose_service_identity_view 与 _verify_restart_targets 的 wheel 分支
    都从这里取值（审查 b7691f4e P1-1：不再依赖 live dict 的隐式中转键）。
    """
    return str((raw.get("build_identity") or {}).get("release_version") or "")


def latest_succeeded_actions(
    store: ManagedServiceDeploymentStore,
) -> dict[str, ServiceControlAction]:
    """Most recent succeeded restart receipt per target (read-only observation)."""
    latest: dict[str, ServiceControlAction] = {}
    if not store.actions_dir.is_dir():
        return latest
    for path in sorted(store.actions_dir.glob("*.json")):
        try:
            action = ServiceControlAction.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if action.action != "restart" or action.status != "succeeded":
            continue
        current = latest.get(action.target)
        try:
            action_updated_ts = datetime.fromisoformat(action.updated_at).timestamp()
        except ValueError:
            action_updated_ts = 0.0
        try:
            current_updated_ts = (
                datetime.fromisoformat(current.updated_at).timestamp()
                if current is not None
                else 0.0
            )
        except ValueError:
            current_updated_ts = 0.0
        if current is None or action_updated_ts > current_updated_ts:
            latest[action.target] = action
    return latest


def _barrier_view(store: ManagedServiceDeploymentStore, service: str) -> dict[str, Any] | None:
    """单服务屏障视图（None=无屏障）；供 identity 视图按服务暴露.

    design 2.2.2.6 / L20：并列 owner 身份、owner 动作状态、``corrupt`` 与
    当前状态**对应的可用出口列表**，交模型判断。
    """
    barrier = store.barriers.blocked(service)
    if barrier is None:
        return None
    view: dict[str, Any] = barrier.to_view()
    view["available_exits"] = ["release", "adopt", "override"]
    view["owner_action_status"] = None
    if barrier.operation_id:
        try:
            owner_action = store.read_action(barrier.operation_id)
        except Exception:  # noqa: BLE001 — 只读探测；视图不因单点坏数据失败
            owner_action = None
        view["owner_action_status"] = owner_action.status if owner_action else None
    return view


_TERMINAL_ACTION_STATUSES = frozenset({"succeeded", "failed"})

# worker 已 return 的记录态（EVO-202614-e838325d rc=3 语义 + design 2.1.3.4）：
# 这些状态只在 worker 进程结束后写入，本身不携带在途副作用；guard4 判定
# 「其他动作真正在途」时以 worker_pid 存活为唯一翻案条件（异常形态保守在途）。
_WORKER_RETURNED_ACTION_STATUSES = frozenset(
    {"starting", "restarted", "verify_evidence_ready"}
)


def _terminal_action_barrier_reason(
    store: ManagedServiceDeploymentStore, service: str
) -> str | None:
    """R3②: 终态 action 仍持屏障的孤儿信号（只读探测）.

    R1 落地后 worker 在消费 receipt 时释放屏障，因此该窗口只出现在
    worker 死亡/中断间隙；非 None 即"需要操作员介入"（覆盖 CLI）。
    """
    barrier = store.barriers.blocked(service)
    if barrier is None or barrier.corrupt or not barrier.operation_id:
        return None
    try:
        action = store.read_action(barrier.operation_id)
    except Exception:  # noqa: BLE001 — 只读探测；视图不因单点坏数据失败
        return "barrier_owner_action_unreadable"
    if action is None:
        return "barrier_owner_action_missing"
    if action.status in _TERMINAL_ACTION_STATUSES:
        return f"terminal_action_holds_barrier status={action.status}"
    return None


def read_all_actions(store: ManagedServiceDeploymentStore) -> list[ServiceControlAction]:
    """Read every action receipt (read-only; unreadable rows are skipped)."""
    actions: list[ServiceControlAction] = []
    try:
        paths = sorted(store.actions_dir.glob("*.json"))
    except OSError:
        return actions
    for path in paths:
        try:
            actions.append(
                ServiceControlAction.from_dict(json.loads(path.read_text(encoding="utf-8")))
            )
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return actions


# 2026-11-02 实测（restart all 连续 11 次 gen363→373 判 failed）：动作状态只有一个，
# 覆盖面却有多个服务。整单判 failed 时，per-service 结论只活在 verify_evidence 文本里，
# 于是 status 出现两处自相矛盾——stage_facts 说 web/feishu/learning failed（其实是
# wecom 那一支失败），generation_lag 说 web 停在 gen361 差 12 代（其实同一份证据里
# 已记 web[ok]。）。这里把证据文本还原成按服务事实：**只读派生，不改动作状态**，
# 且对已存在的历史回执立即生效（无需重写数据）。
_VERIFY_TOKEN_RE = re.compile(r"([a-z][a-z0-9_]*)\[([^\]]*)\]")
# 判据缺失 ≠ 失败：manifest 没写/被跳过时机器没看过，不能据此定罪。
_VERIFY_UNCONFIRMED_REASONS = frozenset({"manifest_missing", "no_manifest_skip"})


def parse_verify_evidence(summary: str) -> dict[str, dict[str, Any]]:
    """把 verify_evidence 文本还原成按服务的结构化事实（纯函数）.

    文本由 ``_verify_restart_targets`` 产出::

        verify=confirmed_ok web[ok pid=68825 head=6bcee73fd68e] wecom[pid_dead:0,...]

    outcome 取值：``ok``（该服务判据通过）/ ``fail``（有明确失败理由）/
    ``unconfirmed``（判据缺失，机器没判定）。证据里没出现的服务不返回条目——
    "没判定过"和"判过通过"必须分得开。
    """
    facts: dict[str, dict[str, Any]] = {}
    for name, inner in _VERIFY_TOKEN_RE.findall(summary or ""):
        fact: dict[str, Any] = {"raw": f"{name}[{inner}]"}
        if inner == "ok" or inner.startswith("ok "):
            fact["outcome"] = "ok"
            for token in inner.split()[1:]:
                key, _, value = token.partition("=")
                if key in {"pid", "head", "adopted_by"} and value:
                    fact[key] = value
        else:
            reasons = [item for item in inner.split(",") if item]
            fact["outcome"] = (
                "unconfirmed"
                if reasons and all(item in _VERIFY_UNCONFIRMED_REASONS for item in reasons)
                else "fail"
            )
            if reasons:
                fact["reasons"] = reasons
        facts[name] = fact
    return facts


def _latest_service_verification(
    actions: list[ServiceControlAction], service: str
) -> tuple[ServiceControlAction, dict[str, Any]] | None:
    """该服务**最近一次被核验过**的动作及其按服务事实（只读派生）.

    与 ``latest_succeeded_actions`` 的差别是"看证据还是看终态"：``restart all``
    整单判 failed，但其中某服务分支被判 ``[ok]``——那条 ok 同样是"该服务已被核验
    到该代"的事实，只是没落成 durable succeeded 回执。取 (代, updated_at,
    action_id) 最大者，确定性；不按 outcome 过滤，失败结论同样要能覆盖更旧的 ok。
    """
    best: tuple[tuple[int, str, str], ServiceControlAction, dict[str, Any]] | None = None
    for action in actions:
        if action.target not in {service, "all"}:
            continue
        fact = parse_verify_evidence(action.verify_evidence).get(service)
        if fact is None:
            continue
        key = (action.deployment_generation, action.updated_at, action.action_id)
        if best is None or key > best[0]:
            best = (key, action, fact)
    if best is None:
        return None
    return best[1], best[2]


def _verification_summary(
    verification: tuple[ServiceControlAction, dict[str, Any]] | None
) -> dict[str, Any] | None:
    """把"最近一次核验"投影成 status 可读字段（durable 与否如实标注）."""
    if verification is None:
        return None
    action, fact = verification
    view: dict[str, Any] = {
        "action_id": action.action_id,
        "target": action.target,
        "generation": action.deployment_generation,
        "outcome": fact.get("outcome"),
        "evidence": str(fact.get("raw") or "")[:200],
        "action_status": action.status,
        # 整单判 failed 而该服务分支判 ok 时，结论来源是"复合动作的分支证据"，
        # 不是一条独立的 durable 成功回执——使用者按此知道该不该再重启。
        "provenance": (
            "composite_branch_evidence"
            if action.status != "succeeded" and fact.get("outcome") == "ok"
            else "action_verify_evidence"
        ),
        "durable_succeeded_receipt": action.status == "succeeded",
    }
    for key in ("pid", "head", "adopted_by", "reasons"):
        if key in fact:
            view[key] = fact[key]
    return view


# 2026-11-01 实测：status 载荷 45570 字符中 32710 全是 generation_lag（逐条展开
# 历史 succeeded 动作，521 条），工具回执被截断后恰好丢掉 per-service 实况。
# 信号应表达"哪个 target 的最近成功重启仍落后"，不是"历史上有过多少条落后"。
_GENERATION_LAG_LIMIT = 8


def _generation_lag_signal(
    actions: list[ServiceControlAction], deployment: Any
) -> list[dict[str, Any]]:
    """落代滞后信号：每 target 只留**最新**一次成功重启，逐条附折叠了多少条.

    先取最新、再判滞后：只保留最新成功重启仍低于 desired 代的 target（最新已在
    目标代 = 该 target 不滞后，此前多少条落后历史都不再报）。折叠计数进
    succeeded_actions，使"瘦身省略了历史"仍可核验；target 取值域就是
    web/feishu/wecom/learning/all 五个，故去重后天然不会丢 target。

    2026-11-02 修（实测：wecom 已在 gen368 重启成功，status 仍报 lag 4/gen364）：
    旧实现先按 `deployment_generation < desired` 过滤再取最新，最新那条成功因
    "已在目标代"被滤掉，次新历史就冒充最新，报出并不存在的滞后。顺序必须
    是"先取最新、再判是否落后"。
    """
    if deployment is None:
        return []
    newest: dict[str, ServiceControlAction] = {}
    collapsed: dict[str, int] = {}
    for action in actions:
        if action.status != "succeeded":
            continue
        collapsed[action.target] = collapsed.get(action.target, 0) + 1
        current = newest.get(action.target)
        if current is None or action.deployment_generation > current.deployment_generation:
            newest[action.target] = action
    entries: list[dict[str, Any]] = []
    for target, action in newest.items():
        if action.deployment_generation >= deployment.generation:
            continue
        entry: dict[str, Any] = {
            "target": target,
            "generation": action.deployment_generation,
            "lag_generations": deployment.generation - action.deployment_generation,
            "succeeded_actions": collapsed.get(target, 1),
        }
        # 回执口径 ≠ 事实口径：durable 成功回执落后，但更晚的动作可能已在
        # verify_evidence 里核到本服务（composite 分支判 ok）。两条分列不合并，
        # 避免用"派生"顶替"durable"，也让"差 12 代"不再冒充未核验。
        if target == "all":
            verified: dict[str, Any] = {}
            for service in _MANAGED_SERVICES:
                verification = _latest_service_verification(actions, service)
                if verification is None:
                    continue
                v_action, v_fact = verification
                verified[service] = {
                    "generation": v_action.deployment_generation,
                    "outcome": v_fact.get("outcome"),
                }
            if verified:
                entry["services_verified"] = verified
        else:
            verification = _latest_service_verification(actions, target)
            if verification is not None:
                v_action, v_fact = verification
                if v_action.deployment_generation > action.deployment_generation:
                    entry["verified_generation"] = v_action.deployment_generation
                    entry["verified_action_id"] = v_action.action_id
                    entry["verified_outcome"] = v_fact.get("outcome")
                    entry["effective_lag_generations"] = max(
                        0, deployment.generation - v_action.deployment_generation
                    )
        entries.append(entry)
    entries.sort(
        key=lambda item: (
            -item.get("effective_lag_generations", item["lag_generations"]),
            str(item["target"]),
        )
    )
    return entries[:_GENERATION_LAG_LIMIT]


def _covering_success_action(
    actions: list[ServiceControlAction],
    *,
    failed_id: str,
    target: str,
    created_at: str,
    generation: int | None,
) -> ServiceControlAction | None:
    """找一个"已在事实层面覆盖该失败"的并发/后续成功动作（只标注，不抹痕）.

    覆盖判据（须同时满足）：非自身、status=succeeded、target 同服务或 all、
    **成功落定时间不早于失败动作创建时间**（即在本失败开始之后才落定）、
    代不低于失败动作（旧代成功不能覆盖新代失败）。

    为什么用 created_at 而不是 updated_at 作界：restart all 与单目标 restart
    并发时，单目标往往**先成功**、all 整单后来才判 failed（2026-11-01 实证
    svc-5964 14:32:47 成功 vs svc-798d1 14:35 收口）。用 updated_at 会把
    这种"已经被成功重启接管"的失败误标成"无人覆盖"。
    返回最早落定的那一个（确定性）。
    """
    failed_ts = _parse_iso(created_at)
    if failed_ts is None:
        return None
    candidates: list[ServiceControlAction] = []
    for action in actions:
        if action.action_id == failed_id or action.status != "succeeded":
            continue
        if action.target not in {target, "all"}:
            continue
        ts = _parse_iso(action.updated_at)
        if ts is None or ts < failed_ts:
            continue
        if (
            isinstance(generation, int)
            and isinstance(action.deployment_generation, int)
            and action.deployment_generation < generation
        ):
            continue
        candidates.append(action)
    if not candidates:
        return None
    return min(candidates, key=lambda action: (action.updated_at, action.action_id))


def _stage_facts_view(
    latest_by_service: dict[str, ServiceControlAction],
    actions: list[ServiceControlAction],
) -> dict[str, dict[str, Any]]:
    """每服务最近动作事实；failed 动作附"已被后续成功覆盖"标注.

    标注不改变 status=failed 这个事实（痕迹保留），只回答"这一条还要不要人管"。
    """
    view: dict[str, dict[str, Any]] = {}
    for service, action in latest_by_service.items():
        entry: dict[str, Any] = {
            "action_id": action.action_id,
            "status": action.status,
            "stage_fact": action.stage_fact,
        }
        # EVO-20261103-4fbe523a：all 记账行的 status 是整单口径，不代表该服务物理
        # 重启事实——gen375/376 连续两代 restart all succeeded 后 wecom 静默停旧代，
        # 裸 succeeded 让读者误判收敛。all 的物理执行面 = _RESTART_ALL_BATCH。
        if action.target == "all" and service not in _RESTART_ALL_BATCH:
            entry["skipped_by_design"] = True
        if action.status == "failed":
            cover = _covering_success_action(
                actions,
                failed_id=action.action_id,
                target=service,
                created_at=action.created_at,
                generation=action.deployment_generation,
            )
            entry["covered"] = cover is not None
            entry["covered_by"] = cover.action_id if cover is not None else None
        # 动作状态是"整单"的，服务结论是"本服务分支"的：restart all 里 3 个服务
        # 已起来、1 个没起来时，整单只能判 failed，但把整单状态直接当成"本服务
        # 失败"就是归因错误（2026-11-02 实证：web/feishu/learning 进程其实已是
        # desired 身份，status 却说它们 failed）。两者都写，各自标明口径。
        fact = parse_verify_evidence(action.verify_evidence).get(service)
        if fact is not None:
            outcome = fact.get("outcome")
            entry["verify_outcome"] = outcome
            entry["verify_evidence"] = str(fact.get("raw") or "")[:200]
            if outcome == "ok":
                entry["service_conclusion"] = "ok"
            elif outcome == "fail":
                entry["service_conclusion"] = "failed"
                if fact.get("reasons"):
                    entry["reasons"] = fact["reasons"]
            else:
                entry["service_conclusion"] = "unconfirmed"
            if outcome == "ok" and action.status != "succeeded":
                entry["conclusion_scope"] = "composite_branch"
                entry["conclusion_note"] = (
                    f"整单判 {action.status}（其余服务分支未通过），本服务分支证据为 ok"
                )
        view[service] = entry
    return view


# 2026-11-02 实测：targets 视图此前对**非终态**动作完全不可见——publish+restart
# 之后下一轮只看到 restart_required=true，分不清"在等我这轮结束"与"卡死了"，
# 只能再取 view=full 或翻 data/ 才知道原因。而同一 restart all 会写 4 条
# per-service barrier/stage_facts（实测 targets 载荷 3610 字符里 stage_facts
# 562=16% 是同一个 action_id 重复四遍），所以这里按 action_id 折叠**一行一个动作**，
# services 字段列出覆盖面，不做每服务展开。
_IN_FLIGHT_LIMIT = 5


def _restart_all_batch_for_deployment(deployment: Any) -> tuple[str, ...]:
    """all 动作的物理/核验覆盖面：source 四服务；wheel 安装形态三服务."""
    if deployment is not None and _deployment_kind(deployment) == _ARTIFACT_KIND_WHEEL:
        return _WHEEL_RESTART_ALL_BATCH
    return _RESTART_ALL_BATCH


def _verify_services_for_target(target: str, deployment: Any = None) -> list[str]:
    """**核验面** = 物理执行面（按部署形态区分）.

    source checkout 的 restart_mirror.sh all 已覆盖四服务（含 wecom）；wheel
    systemd 安装形态只管理 web/feishu/learning 三个单元。核验面必须与真实
    执行面同源，否则会重现 2026-11-02 的错位误判。
    """
    if target == "all":
        return list(_restart_all_batch_for_deployment(deployment))
    return [target]


def _services_for_target(target: str) -> list[str]:
    """动作的**展示覆盖面**（in_flight 折叠用）= 受管服务全集.

    刻意与 ``_RESTART_ALL_BATCH``（核验面）不同：in_flight 折叠要回答"这次操作
    影响哪些服务的运行准入"，all 期间 wecom 的新运行准入仍被屏障卡住，所以它
    仍在这 4 行里（tests/unit/test_service_status_in_flight.py 锁这一点）。
    "all 是否重启过 wecom"由核验面回答，别用本函数的返回值下结论。
    """
    return list(_MANAGED_SERVICES) if target == "all" else [target]


def _in_flight_signal(
    actions: list[ServiceControlAction], *, now: datetime
) -> list[dict[str, Any]]:
    """非终态动作摘要（只读派生）：回答"为什么还没生效、还差什么、什么时候轮到".

    终态动作不在此列（历史由 generation_lag / stage_facts 表达），故该信号为空
    是常态，不是"没读到"。
    """
    rows: list[dict[str, Any]] = []
    for action in actions:
        if action.status in _TERMINAL_ACTION_STATUSES:
            continue
        gates = list(pending_gates_for_action(action))
        ts = _parse_iso(action.updated_at)
        when = _WHEN_TEXT.get(action.status, "动作推进中：worker 按状态机推进，无固定延迟")
        if "waiting_for_requester_exit" in gates:
            when = _WHEN_TEXT["waiting_for_requester_exit"]
        row: dict[str, Any] = {
            "action_id": action.action_id,
            "action": action.action,
            "status": action.status,
            "target": action.target,
            "services": _services_for_target(action.target),
            "generation": action.deployment_generation,
            "age_s": round((now - ts).total_seconds()) if ts is not None else None,
            "when": when,
        }
        if gates:
            row["gates"] = gates
        rows.append(row)
    # 最新（age 最小）优先；缺时间戳的排最后，不被排序静默丢成第一条
    rows.sort(key=lambda row: (row["age_s"] is None, row["age_s"] or 0))
    return rows[:_IN_FLIGHT_LIMIT]


def _restart_all_coverage_view() -> dict[str, Any]:
    """all 物理/核验/回执覆盖（四服务统一后静态缺口为空）.

    保留字段形态供既有 status 消费方兼容：physical_batch 现为四服务，
    uncovered_services 为空列表；不再有 skipped_by_design 的批外服务。
    """
    return {
        "physical_batch": list(_RESTART_ALL_BATCH),
        "uncovered_services": [
            s for s in _MANAGED_SERVICES if s not in _RESTART_ALL_BATCH
        ],
        "note": (
            "restart target=all 的物理执行面、核验面与回执归属面统一为四服务"
            "（web/feishu/wecom/learning）；uncovered_services 恒为空。"
            "历史字段形态保留以兼容既有 status 消费方。"
        ),
    }


def _display_idle_states(store: ManagedServiceDeploymentStore) -> dict[str, dict[str, str]]:
    """One point-in-time learning probe per read-only lifecycle view."""
    runtime_root = str(store.data_dir.parent)
    idle_state: dict[str, dict[str, str]] = {}
    display_learning_probe = cache(learning_busy_reason_for_display)
    for target in ("web", "feishu", "wecom", "learning", "all"):
        state, detail = _target_idle_state(
            target=target, runtime_root=runtime_root, data_dir=store.data_dir,
            display_learning_probe=display_learning_probe,
        )
        idle_state[target] = {"state": state, "detail": detail}
    return idle_state


def compose_lifecycle_evidence_view(store: ManagedServiceDeploymentStore) -> dict[str, Any]:
    """只读证据面（design 2.2.2.6 / tasks 9.1）：只**增**字段，不新增门禁.

    覆盖 L19（evidence_refs）、L20（屏障可用出口）、L22（idle_state 三态）、
    L24（audit_signals）与门禁分级表。读取路径零副作用：不建目录、不加锁。
    """
    actions = read_all_actions(store)
    latest_by_service: dict[str, ServiceControlAction] = {}
    for action in actions:
        for service in _MANAGED_SERVICES:
            if action.target not in {service, "all"}:
                continue
            current = latest_by_service.get(service)
            if current is None or action.updated_at > current.updated_at:
                latest_by_service[service] = action

    available_exits: list[dict[str, Any]] = []
    orphan_barrier: list[str] = []
    barrier_dir_changed: list[str] = []
    for service in _MANAGED_SERVICES:
        barrier = store.barriers.blocked(service)
        if barrier is None:
            continue
        available_exits.append(
            {
                "gate": "barrier",
                "service": service,
                "exits": ["release", "adopt", "override"],
            }
        )
        reason = _terminal_action_barrier_reason(store, service)
        if reason:
            if reason.startswith("terminal_action"):
                orphan_barrier.append(service)
            else:
                barrier_dir_changed.append(f"{service}: {reason}")

    for action in actions:
        gates = pending_gates_for_action(action)
        if not gates:
            continue
        exits = sorted(
            {
                entry.exit_action
                for gate in gates
                if (entry := classify_gate(gate)) is not None and entry.exit_action
            }
        )
        for gate in gates:
            available_exits.append(
                {
                    "gate": gate,
                    "action_id": action.action_id,
                    "target": action.target,
                    "exits": exits,
                }
            )

    deployment = store.read()
    generation_lag = _generation_lag_signal(actions, deployment)

    waiting_timeout: list[dict[str, Any]] = []
    now = system_local_now()
    timeout_s = _REQUESTER_EXIT_TIMEOUT_S + _IDLE_TIMEOUT_S + _STALE_WAITING_MARGIN_S
    for action in actions:
        if not action.status.startswith("waiting"):
            continue
        ts = _parse_iso(action.updated_at)
        if ts is None:
            continue
        age = (now - ts).total_seconds()
        if age > timeout_s:
            waiting_timeout.append(
                {"action_id": action.action_id, "status": action.status, "age_s": round(age)}
            )

    idle_state = _display_idle_states(store)

    stage_facts = _stage_facts_view(latest_by_service, actions)
    evidence_refs = {
        service: {"action_id": action.action_id, "reason_ref": action.reason_ref}
        for service, action in latest_by_service.items()
        if action.reason_ref
    }
    return {
        "available_exits": available_exits,
        "gate_classification": gate_classification_view(),
        "compat_retirement": compat_retirement_view(),
        "idle_state": idle_state,
        "stage_facts": stage_facts,
        "evidence_refs": evidence_refs,
        # EVO-20261103-4fbe523a：静态覆盖缺口投影（实现见 _restart_all_coverage_view）。
        "restart_all_coverage": _restart_all_coverage_view(),
        "audit_signals": {
            "generation_lag": generation_lag,
            "orphan_barrier": orphan_barrier,
            "barrier_dir_changed": barrier_dir_changed,
            "waiting_timeout": waiting_timeout,
            "in_flight": _in_flight_signal(actions, now=now),
        },
    }


# 2026-09-24 修正: 8903 起（镜像权威端口）——8902 属旧主区残留口径，
# 判活扫描含 8902 时会把旧主区/无关监听误当 web（与 plist 错指同类）。
_WEB_PORT_FALLBACK_RANGE = ("8903", "8905")


def _web_port_listener_pid() -> int | None:
    """web 端口监听者 pid（单一权威探针=端口，fail-open）.

    2026-09-24 13:08 实证：guard 与权威通道并发重启（端口空窗 detect_fail），
    双 web 抢端口一活一死，死的（29502）写的 manifest 留下死 pid → 面板
    live_pid_not_running 误报而真实服务（29418）正监听。manifest 是
    last-writer 观察面，可被短命写者污染；端口不会被污染——有监听者即有服务。
    """
    try:
        out = subprocess.run(
            ["lsof", "-nP", f"-tiTCP:{_WEB_PORT_FALLBACK_RANGE[0]}-{_WEB_PORT_FALLBACK_RANGE[1]}",
             "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
    except Exception:  # noqa: BLE001 — 探测不可得 → None（不兜底）
        return None
    for token in out.split():
        try:
            pid = int(token)
        except ValueError:
            continue
        try:
            cmd = subprocess.run(
                ["ps", "-o", "command=", "-p", str(pid)],
                capture_output=True, text=True, timeout=5, check=True,
            ).stdout.strip()
        except Exception:  # noqa: BLE001
            return None
        if cmd and "llm_loop" in cmd:
            return pid
    return None


def _guard_code_drift_view(recorded: Any) -> dict[str, Any]:
    """服务启动时的守卫代码指纹 vs 源码树当前指纹（只读事实，不触发任何动作）.

    - 记录缺失（旧 manifest）/源码树不可读/helper 不可用 → ``status=unknown``，
      不伪造"一致"（未知与一致是两件事）。
    - ``status=stale``：该服务在跑的守卫代码（命令闸/安全层）与源码树不同 →
      publish + restart 之后才是新判定。

    刻意**不**并入 ``restart_required``：那是动作项（会驱动重启流程），这是信息项。
    两处口径后果不同，强行统一等于把决策放松到最宽松那层（2026-11-01 教训）。
    """
    if not isinstance(recorded, dict) or not recorded:
        return {"status": "unknown", "reason": "manifest_missing_guard_code"}
    try:
        from llm_loop.core.guard_code import (
            GUARD_MODULES,
            guard_code_fingerprint,
            repo_source_root,
        )
    except Exception:  # noqa: BLE001 — 不可得即未知，不编造
        return {"status": "unknown", "reason": "helper_unavailable"}
    # 基准 = 可编辑源码树（由加载路径 .releases/<sha>/ 反推）。不能拿 manifest 的
    # workspace_root：它在 release 部署下就是 release 目录本身，比对恒等 → 永远
    # 报"一致"，正是要防的那种静默误判。
    pkg = repo_source_root()
    if pkg is None:
        # 源码树里没有本包 → 不可判定，不把"全部 missing"误报成 stale
        return {"status": "unknown", "reason": "source_root_has_no_llm_loop_package"}
    current = guard_code_fingerprint(pkg)
    changed = [m for m in GUARD_MODULES if recorded.get(m) != current.get(m)]
    if not changed:
        return {"status": "current"}
    return {
        "status": "stale",
        "changed": changed,
        "note": (
            "该服务启动时加载的守卫代码与源码树不一致——命令闸/安全层仍是旧逻辑，"
            "publish + restart 后才生效；未自动计入 restart_required（信息项，非动作项）"
        ),
    }


def compose_guard_code_freshness(store: ManagedServiceDeploymentStore) -> dict[str, Any]:
    """各服务守卫代码时效（stale / current / unknown）——只读小节.

    独立成节而不是塞进 ``compose_service_identity_view`` 的 ``live``：那个函数
    已在 function-lines 棘轮上限（零增长），新增字段走独立函数；同时刻意不并入
    ``restart_required``——那是动作项，本小节是信息项（口径分层）。
    """
    out: dict[str, Any] = {}
    for service in _MANAGED_SERVICES:
        manifest_path = store.runtime_dir / f"runtime_manifest.{service}.json"
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            out[service] = {"status": "unknown", "reason": "manifest_unreadable"}
            continue
        out[service] = _guard_code_drift_view(raw.get("guard_code"))
    return out


def compose_service_identity_with_guard_freshness(
    store: ManagedServiceDeploymentStore,
) -> dict[str, Any]:
    """identity view + 每服务 live 里挂 ``guard_code_drift``（不新增顶层键）.

    为什么要包一层：``compose_service_identity_view`` 与工具的 ``execute`` 都已在
    function-lines 棘轮上限（零增长）。挂在既有的 ``live`` 上，调用方只换被调函数
    名、换行数不变，就不必为一行信息去动两个封顶函数的行数。
    """
    view = compose_service_identity_view(store)
    freshness = compose_guard_code_freshness(store)
    for service, entry in (view.get("services") or {}).items():
        if isinstance(entry, dict) and isinstance(entry.get("live"), dict):
            entry["live"]["guard_code_drift"] = freshness.get(service) or {
                "status": "unknown",
                "reason": "manifest_unreadable",
            }
    return view


def _receipt_stable_view(
    succeeded: dict[str, ServiceControlAction],
    service: str,
    deployment: Any,
    live: dict[str, Any],
) -> dict[str, Any] | None:
    """succeeded 重启回执的服务级视图（自包含，含 worker 侧核验裁决）.

    2026-11-02：回执原先只表达"哪一代成功重启过"，不含核验裁决，于是下一轮
    status 看到"有回执"仍须自行再观测一次才敢说"已生效"。现把 verify_verdict /
    verify_evidence / created_at 一并带出，使回执自证"物理重启完成且已按该代
    核验过"；核验证据截断到 240 字符，完整源经 action 文件可回读。
    """
    # 回执归属面按部署形态取真实 all 覆盖：source checkout 四服务（含 wecom），
    # wheel/systemd 三单元（无 wecom）。批外服务不得把 all 回执当作本服务物理
    # 重启事实；保留 applies=False 标注语义。
    batch = _restart_all_batch_for_deployment(deployment)
    candidates = [
        action
        for target, action in succeeded.items()
        if target == service or (target == "all" and service in batch)
    ]
    receipt = max(candidates, key=lambda a: a.updated_at) if candidates else None
    if receipt is None:
        return None
    receipt_all_not_applicable = (
        receipt.target == "all" and service not in batch
    )
    matches = deployment is not None and receipt.deployment_generation == deployment.generation
    stable: dict[str, Any] = {
        "action_id": receipt.action_id,
        "target": receipt.target,
        "generation": receipt.deployment_generation,
        "succeeded_at": receipt.updated_at,
        "created_at": receipt.created_at,
        "git_head": deployment.git_head if matches and deployment else None,
        "matches_desired_generation": matches,
        # 核验事实（worker 采集的三态证据）：confirmed_ok / confirmed_fail /
        # criterion_absent。空串 = 旧回执未采集，不冒充"核验通过"。
        "verify_verdict": receipt.verify_verdict,
        "verify_evidence": receipt.verify_evidence[:240],
        # 审查修复（R2 P2-2）：all 未物理重启本服务（批外）时显式标注，
        # 消费方不得据此认定该服务已按本代重启。
        "applies": not receipt_all_not_applicable,
    }
    if matches and deployment and _deployment_kind(deployment) == _ARTIFACT_KIND_WHEEL:
        stable.update({"artifact_kind": _ARTIFACT_KIND_WHEEL, "version": deployment.version,
                       "wheel_sha256": deployment.wheel_sha256, "release_dir": deployment.release_dir})
    if deployment is not None and receipt.deployment_generation < deployment.generation:
        # R3①降级/R6: live 健康而回执落后只作完整性事实展示（直连
        # 重启是合法无回执路径），不进 restart_required。
        stable["lag_generations"] = deployment.generation - receipt.deployment_generation
        stable["stale"] = bool(live.get("matches_desired_generation"))
        if stable["stale"]:
            stable["note"] = "live 进程已新于回执（直连重启未写 durable 回执）；以 live 为准"
    else:
        # design 2.2.2.6: lag_generations 恒定存在（0=无代差，只读证据）。
        stable["lag_generations"] = 0
    return stable


def _live_service_identity(
    service: str,
    manifest_path: Path,
    deployment: ManagedServiceDeployment | None,
    *,
    allow_port_fallback: bool = True,
) -> dict[str, Any]:
    """单服务 live 身份事实（自 ``compose_service_identity_view`` 原样抽出）。

    职责：manifest 读取（pid/started_at/git_head/build/release_version 等）
    → web 端口兜底（manifest pid 死但端口有监听者时以端口为准）→
    desired 代次到达性推断（wheel 比对 release_version、source 比对
    git_head；推断显式标注 inferred，并列原始证据）。
    """
    live: dict[str, Any] = {"manifest_present": manifest_path.is_file()}
    raw: dict[str, Any] = {}
    if live["manifest_present"]:
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            pid = int(raw.get("pid") or 0)
            live.update(
                {
                    "pid": pid or None,
                    "pid_alive": _pid_alive(pid),
                    "started_at": raw.get("started_at"),
                    "git_head": raw.get("git_head"),
                    "build": raw.get("build_identity") or {},
                    # P1-1（审查 b7691f4e）：wheel 比对键的扁平镜像，
                    # 与 _verify_restart_targets 同源于 _manifest_release_version。
                    "release_version": _manifest_release_version(raw),
                    "wheel_sha256": (raw.get("build_identity") or {}).get("wheel_sha256", ""),
                    "release_dir": (raw.get("build_identity") or {}).get("release_dir", ""),
                    "model_ref": raw.get("model_ref"),
                    "provider_id": raw.get("provider_id"),
                    "config_hash": raw.get("config_hash"),
                    "audit_write_health": raw.get("audit_write_health") or {},
                    "semantic_scopes": raw.get("semantic_scopes") or {},
                    "semantic_scope_sources": raw.get("semantic_scope_sources") or {},
                }
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            live["manifest_error"] = True
    # 2026-09-24 13:08 端口兜底：manifest pid 死但端口有 llm_loop 监听者 →
    # 以端口监听者为准（pid_source=port_listener），manifest 原值降级为
    # manifest_pid 保留展示。只修 web（feishu/learning 无统一端口口径），
    # 只在"manifest 声称的 pid 已死"时触发——活 pid 仍以 manifest 为准，
    # 不引入常态双探针抖动。
    if (
        allow_port_fallback
        and service == "web"
        and live.get("pid")
        and not live.get("pid_alive")
        and not live.get("manifest_error")
    ):
        port_pid = _web_port_listener_pid()
        if port_pid is not None:
            live["manifest_pid"] = live.get("pid")
            live["manifest_pid_alive"] = False
            live["pid"] = port_pid
            live["pid_alive"] = True
            live["pid_source"] = "port_listener"
    if deployment is not None and not live.get("manifest_error"):
        # L8: live 代探测——runtime manifest 不携带 generation，只能用
        # 身份键与 desired 的相等性**推断**"live 是否已达到期望代"。
        # 这是推断而非身份事实：显式标注 inferred 并并列原始证据（pid/
        # manifest/head/started_at），由模型自行判断，不以推断冒充身份。
        # DESIGN-20261107 §3.2：wheel deployment 没有 git_head——比对键
        # 是 manifest build_identity.release_version == desired.version；
        # source checkout（v1/v2）仍比对精确 git_head。
        if _deployment_kind(deployment) == _ARTIFACT_KIND_WHEEL:
            live_release = str(live.get("release_version") or "")
            identity_matches = not manifest_identity_problems(raw, deployment)
            desired_evidence: dict[str, Any] = {
                "artifact_kind": _ARTIFACT_KIND_WHEEL,
                "desired_version": deployment.version,
                "live_release_version": live_release,
                "desired_wheel_sha256": deployment.wheel_sha256,
                "live_wheel_sha256": live.get("wheel_sha256", ""),
                "desired_release_dir": deployment.release_dir,
                "live_release_dir": live.get("release_dir", ""),
            }
        else:
            identity_matches = str(live.get("git_head") or "") == deployment.git_head
            desired_evidence = {
                "artifact_kind": _ARTIFACT_KIND_SOURCE,
                "desired_git_head": deployment.git_head,
            }
        live["matches_desired_generation"] = bool(live.get("pid_alive")) and identity_matches
        # design 2.2.2.6: live 代次只是推断事实，显式标注 inferred。
        live["inferred"] = True
        live["matches_desired_generation_inferred"] = True
        live["matches_desired_generation_evidence"] = {
            "pid": live.get("pid"),
            "pid_alive": live.get("pid_alive"),
            "git_head": live.get("git_head"),
            "started_at": live.get("started_at"),
            # 只暴露文件名，不落绝对私有路径到模型可读产物（spec 4.3-3）。
            "manifest": manifest_path.name,
            "manifest_present": bool(live.get("manifest_present")),
            **desired_evidence,
        }
    return live


def compose_service_identity_view(store: ManagedServiceDeploymentStore) -> dict[str, Any]:
    """Desired/live/stable identity view per managed service (read-only).

    - desired: operator-published deployment (generation + git_head + roots).
    - live: each service's own startup runtime manifest (pid/started_at/git_head).
    - stable: the latest succeeded controlled-restart receipt covering the
      service.  ``git_head`` is asserted only when that receipt still matches
      the current desired generation; older receipts keep generation-only
      facts (no invented identity).
    """
    deployment = store.read()
    succeeded = latest_succeeded_actions(store)
    # 全量动作只用于"最近一次核验"派生（复合动作的分支证据在 failed 整单里）。
    actions = read_all_actions(store)
    services: dict[str, Any] = {}
    for service in _MANAGED_SERVICES:
        manifest_path = store.runtime_dir / f"runtime_manifest.{service}.json"
        live = _live_service_identity(service, manifest_path, deployment)
        stable = _receipt_stable_view(succeeded, service, deployment, live)
        # 最近一次**核验**（可能来自整单判 failed 的复合动作分支证据）。与 stable
        # 并列而不是替换：stable 是 durable 回执事实，verify 是动作证据事实。
        verification = _verification_summary(_latest_service_verification(actions, service))
        if (
            stable is not None
            and verification is not None
            and verification.get("outcome") == "ok"
            and int(verification.get("generation") or 0) > int(stable.get("generation") or 0)
        ):
            stable = dict(stable)
            stable["verified_generation"] = verification.get("generation")
            stable["verified_action_id"] = verification.get("action_id")
            stable["verified_provenance"] = verification.get("provenance")
            stable["effective_lag_generations"] = max(
                0,
                int((deployment.generation if deployment else 0) or 0)
                - int(verification.get("generation") or 0),
            )
            stable["note"] = (
                f"durable 成功回执停在 gen{stable.get('generation')}，但本服务已在 "
                f"gen{verification.get('generation')} 由 {verification.get('action_id')} "
                f"核验通过（{verification.get('provenance')}）——回执口径落后，"
                "实际未落后，不必仅为追平回执而重启"
            )
        reasons: list[str] = []
        if deployment is None:
            reasons.append("desired_deployment_missing")
        elif not live["manifest_present"]:
            reasons.append("live_manifest_missing")
        elif live.get("manifest_error"):
            reasons.append("live_manifest_unreadable")
        else:
            if live.get("pid") and not live.get("pid_alive"):
                reasons.append("live_pid_not_running")
            if _deployment_kind(deployment) == _ARTIFACT_KIND_WHEEL:
                raw = _read_runtime_manifest(store, service) or {}
                reasons.extend("live_" + reason for reason in manifest_identity_problems(raw, deployment))
            else:
                live_head = str(live.get("git_head") or "")
                if not live_head:
                    reasons.append("live_git_head_missing")
                elif live_head != deployment.git_head:
                    reasons.append(
                        f"live_git_head_mismatch live={live_head} desired={deployment.git_head}"
                    )
        services[service] = {
            "live": live,
            "stable": stable,
            # 最近一次机械核验（含复合动作分支证据）；与 stable 并列，不互相顶替。
            "verify": verification,
            "restart_required": bool(reasons),
            "reasons": reasons,
            # §8.3: 准入屏障按服务可见——屏障仍活跃 = "受影响未恢复"，
            # 恢复路径是操作员覆盖 CLI 或后续操作接管，不得静默消失。
            "admission_barrier": _barrier_view(store, service),
            # R3②: 终态 action 仍持屏障（孤儿屏障）→ 需要操作员介入的
            # 唯一硬信号；正常 receipt 消费路径会先把它清掉。
            "terminal_action_barrier": _terminal_action_barrier_reason(store, service),
        }
    from llm_loop.runtime.cli_processes import cli_process_view

    return {
        "deployment": deployment.to_dict() if deployment else None,
        "services": services,
        "cli_processes": cli_process_view(store.data_dir, deployment),
        "admission_barriers": [b.to_view() for b in store.barriers.snapshot()],
        # design 2.2.2.6 / tasks 9.1：只读证据面（可用出口/分级表/空闲三态/
        # 阶段事实/证据引用/审计信号）。只增字段，不新增任何阻断行为。
        **compose_lifecycle_evidence_view(store),
        # 显示事实：服务器本地时区 UTC 偏移（分钟，含夏令时实时值）。前端据此
        # 把 ISO 时间渲染为"服务器挂钟"，与访问设备的浏览器时区无关。
        "server_tz_offset_minutes": round(
            cast(timedelta, system_local_now().utcoffset()).total_seconds() // 60
        ),
    }


def compose_runtime_convergence_strip(store: ManagedServiceDeploymentStore) -> dict[str, Any]:
    """Small coordination-board projection; no action history or port probes.

    Manifest artifact match is inferred, not a durable restart receipt.
    CLI coverage is limited to lock-backed registered processes.
    """
    from llm_loop.runtime.cli_processes import cli_process_view

    desired = store.read()
    services: dict[str, Any] = {}
    for service in _MANAGED_SERVICES:
        live = _live_service_identity(service, store.runtime_dir / f"runtime_manifest.{service}.json",
                                      desired, allow_port_fallback=False)
        if desired is None or not live.get("manifest_present") or live.get("manifest_error"):
            state = "unverified"
        elif not live.get("pid_alive"):
            state = "not_running"
        elif live.get("matches_desired_generation"):
            state = "artifact_matches"
        else:
            state = "update_required"
        services[service] = {"state": state, "pid": live.get("pid"),
                             "git_head": live.get("git_head"), "version": live.get("release_version"),
                             "wheel_sha256": live.get("wheel_sha256"), "inferred": True}
    return {"desired_generation": desired.generation if desired else None,
            "desired_git_head": desired.git_head if desired else None,
            "desired_version": desired.version if desired else None,
            "services": services, "cli": cli_process_view(store.data_dir, desired)}


def compose_convergence_view(store: ManagedServiceDeploymentStore) -> dict[str, Any]:
    """Read-only per-service convergence snapshot (EVO-20260924-dc3c7c78).

    纯派生自 :func:`compose_service_identity_view`：``lagging`` = 最新
    succeeded 受控重启回执尚未覆盖当前 desired generation 的服务（含从未有
    succeeded 回执的服务）。只读证据面——不新增门禁/锁/restart action；
    用途是让 publish/update 成功回执在"同一眼"暴露代差，替代事后告警发现。
    """
    view = compose_service_identity_view(store)
    deployment = view.get("deployment") or {}
    desired_generation = deployment.get("generation")
    services: dict[str, Any] = {}
    lagging: list[str] = []
    effective_lagging: list[str] = []
    for service, svc in sorted((view.get("services") or {}).items()):
        stable = (svc or {}).get("stable") or {}
        stable_generation = stable.get("generation")
        converged = (
            desired_generation is not None
            and stable_generation is not None
            and stable_generation == desired_generation
        )
        verify = (svc or {}).get("verify") or {}
        verified_generation = (
            verify.get("generation") if verify.get("outcome") == "ok" else None
        )
        verified_converged = (
            desired_generation is not None
            and verified_generation is not None
            and verified_generation == desired_generation
        )
        services[service] = {
            "stable_generation": stable_generation,
            "lag_generations": stable.get("lag_generations"),
            "converged": converged,
            # 核验口径：动作证据里判过 ok 的代（含整单 failed 的复合动作分支）。
            # 与 converged 并列，"回执落后 ≠ 没核过"必须能同时表达。
            "verified_generation": verified_generation,
            "verified_converged": verified_converged,
            "effective_converged": converged or verified_converged,
        }
        if not converged:
            lagging.append(service)
        if not (converged or verified_converged):
            effective_lagging.append(service)
    return {
        "desired_generation": desired_generation,
        "services": services,
        "lagging": lagging,
        "effective_lagging": effective_lagging,
        "read_only": True,
        "note": (
            "lagging=尚无覆盖当前 desired generation 的 succeeded restart "
            "receipt（含从未有 succeeded 回执的服务）；effective_lagging 再扣除"
            "已被动作证据核验到目标代的服务（verified_converged）——两者分列，"
            "不改 durable 回执口径。收敛是异步事实，本块只读、不派发 restart"
        ),
    }


def _append_exit_audit(store: ManagedServiceDeploymentStore, record: Mapping[str, Any]) -> None:
    """append-only 出口审计（L2/任务 7.4）：否决/接管/释放/拒绝各留一行。

    每行必含非空 reason 与操作者身份；重复行使否决产生多行而非覆盖。
    审计失败只告警，绝不阻断调用者（fail-open）。
    """
    audit_dir = store.data_dir / "audit"
    try:
        audit_dir.mkdir(parents=True, exist_ok=True)
        payload = {"ts": _local_now(), **dict(record)}
        with (audit_dir / "service_control_exits.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError as exc:
        logger.warning("service-control exit audit append failed: %s", exc)


def _emit_terminal_event(store: ManagedServiceDeploymentStore, action: ServiceControlAction) -> None:
    """EVO-20260924-8266b693 A：终态（succeeded/failed）写统一事件流。

    失败只落私有 service-control 台账时无主动反馈通道——受理回执之外，
    succeeded/failed 终态事件进 requester 会话的事件流（event_stream 可检索，
    scope=workspace 亦可见）。fail-open：事件写入失败不阻断状态转移
    （audit 台账仍由调用方负责）。
    """
    if action.status not in {"succeeded", "failed"}:
        return
    sid = str(action.requester_session_id or "").strip()
    if not sid:
        return
    try:
        from llm_loop.event_log.store import EventStore

        event_store = EventStore(store.data_dir / "event_logs", enabled=True)
        event_store.append(
            sid,
            "service_action_terminal",
            {
                "action_id": action.action_id,
                "action": action.action,
                "target": action.target,
                "status": action.status,
                "generation": action.deployment_generation,
                "updated_at": action.updated_at,
                "detail": str(action.detail or "")[:200],
                "reason_ref": action.reason_ref,
                "acknowledged_at": action.acknowledged_at,
            },
        )
    except Exception as exc:  # noqa: BLE001 — 事件流不可用时 fail-open
        logger.warning("service-control terminal event append failed: %s", exc)


def _load_overrides(raw: str) -> list[dict[str, Any]]:
    """解析 action.model_override：JSON list（兼容单条 dict 旧格式）。"""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if isinstance(parsed, dict):
        return [parsed]
    return []


def _override_gates_for_action(action: ServiceControlAction) -> str:
    """worker 注入脚本用的 gate 列表（仅 consistency 类，逗号分隔）。"""
    gates = [str(item.get("gate") or "") for item in _load_overrides(action.model_override)]
    return ",".join(gate for gate in gates if gate)


# 该 action 当前状态下可被 override 推进的门禁（只读派生；不新增门禁）。
_MANAGED_SERVICE_SET = frozenset(_MANAGED_SERVICES)
_PRECOMMIT_GATES: tuple[str, ...] = (
    "precheck:active_run",
    "precheck:dual_root",
    "precheck:root_source",
    "precheck:knowledge_binding",
    "precheck:knowledge_store",
)
_VERIFY_GATE = "verify"


def pending_gates_for_action(action: ServiceControlAction) -> tuple[str, ...]:
    """该 action 当前状态下可被 override 推进的 gate 列表（只读）。

    - waiting 态：仅对应 waiting gate；
    - 未进入终态（accepted/waiting/running）：脚本预检门（模型可预声明举证）；
    - restarted/verify_evidence_ready：核验门。
    终态（succeeded/failed）不再有 override 门——恢复路径是新动作 adopt/restart。
    """
    if action.status in {"succeeded", "failed"}:
        return ()
    if action.status == "waiting_for_requester_exit":
        return ("waiting_for_requester_exit",)
    if action.status == "waiting_for_idle":
        return ("waiting_for_idle",)
    if action.status in {"restarted", "verify_evidence_ready", "starting"}:
        return (_VERIFY_GATE,)
    if action.status == "running":
        return (*_PRECOMMIT_GATES, _VERIFY_GATE)
    # accepted / 其它非终态
    return _PRECOMMIT_GATES


_WHEN_TEXT: dict[str, str] = {
    "accepted": "worker 启动后自动接手（无固定延迟）",
    "running": "物理重启进行中",
    "restarted": "物理重启已完成，等待证据核验",
    "verify_evidence_ready": "证据已采集，等待模型裁决",
    "starting": "进程存活但 warmup/健康未就绪，等待延迟核验自动对账",
    "waiting_for_requester_exit": "本轮 requester run 结束时 worker 自动接手（无固定延迟）",
    "waiting_for_idle": "目标空闲后 worker 自动接手（无固定延迟）",
}


def next_check_for_action(
    action: ServiceControlAction, *, extra_gates: Sequence[str] = ()
) -> dict[str, Any] | None:
    """非终态动作的「下一轮怎么验」契约（只读派生，不新增门禁）。

    两阶段等待真正的缺口不是没有出口（自然出口＝本轮 run 结束，异常出口＝
    override＋证据），而是回执没说清"什么时候生效、下一轮查什么、按什么判
    定"。把这三样写成键，受理态就冒充不了完成态。终态返回 None。

    ``extra_gates``：调用方知道、但 ``pending_gates_for_action`` 未列出的门
    （例如 web 两阶段门在 accepted 态尚未落到 status 上），原样并入。
    """
    if action.status in {"succeeded", "failed"}:
        return None
    gates = tuple(dict.fromkeys((*pending_gates_for_action(action), *extra_gates)))
    when = _WHEN_TEXT.get(action.status, "动作推进中：worker 按状态机推进，无固定延迟")
    if "waiting_for_requester_exit" in gates:
        when = _WHEN_TEXT["waiting_for_requester_exit"]
    payload: dict[str, Any] = {
        "action": "status",
        "action_id": action.action_id,
        "target": action.target,
        "expected_generation": action.deployment_generation,
        "when": when,
        "verify": [f"service_control(action=status, action_id={action.action_id})"],
        "assert": (
            "action.status=succeeded 且 live.git_head=desired.git_head"
            "（status 的 convergence.lagging 不再含该服务）"
        ),
    }
    if gates:
        payload["gates"] = list(gates)
    if "waiting_for_requester_exit" in gates:
        payload["exits"] = [
            {"kind": "natural", "how": "结束本轮 requester run，worker 自动接手"},
            {
                "kind": "override",
                "how": (
                    "service_control(action=override, gate=waiting_for_requester_exit, "
                    "evidence=...)——须能证明 requester run 实际已不在活动"
                ),
            },
        ]
    return payload


def release_admission_barrier(
    store: ManagedServiceDeploymentStore,
    *,
    service: str,
    reason: str,
    expected_operation_id: str = "",
    evidence: str = "",
    force: bool = False,
    operator: str = "model",
) -> dict[str, Any]:
    """模型侧屏障释放出口（design 2.2.2.2 / L2）。

    幂等：屏障已不存在返回 already_absent（不报错）。owner 不匹配且非 force
    返回冲突事实与当前 owner（不静默）。force 仅对损坏/未知 owner 屏障生效。
    """
    service = str(service or "").strip()
    if service not in _MANAGED_SERVICE_SET:
        raise ValueError(f"unsupported service: {service!r}")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("release requires a non-empty reason")

    current = store.barriers.blocked(service)
    if current is None:
        _append_exit_audit(
            store,
            {"event": "release", "service": service, "operator": operator,
             "reason": reason, "already_absent": True},
        )
        return {"released": False, "already_absent": True, "service": service}

    owner = "" if current.corrupt else current.operation_id
    if current.corrupt and not force:
        _append_exit_audit(
            store,
            {"event": "release_rejected", "service": service, "operator": operator,
             "reason": reason, "corrupt_requires_force": True},
        )
        return {
            "released": False,
            "corrupt_requires_force": True,
            "service": service,
            "hint": "损坏屏障需 release(force=true, reason=...) 才可清除",
        }
    expected = str(expected_operation_id or "").strip()
    if not force and expected and expected != owner:
        _append_exit_audit(
            store,
            {"event": "release_rejected", "service": service, "operator": operator,
             "reason": reason, "expected_operation_id": expected, "current_owner": owner},
        )
        return {
            "released": False,
            "conflict": {"current_owner": owner, "expected_operation_id": expected},
            "service": service,
            "hint": "owner 不匹配；不带 expected_operation_id 可释放当前 owner，或核对 status",
        }

    released = (
        store.barriers.force_release(service, reason=reason)
        if force
        else store.barriers.release(service, operation_id=owner)
    )
    _append_exit_audit(
        store,
        {"event": "release", "service": service, "operator": operator, "reason": reason,
         "evidence": str(evidence or ""), "previous_owner": owner, "force": force,
         "released": bool(released)},
    )
    if not released:
        return {"released": False, "already_absent": True, "service": service}
    return {"released": True, "service": service, "previous_owner": owner, "force": force}


def reap_orphaned_service_barriers(
    store: ManagedServiceDeploymentStore,
) -> list[dict[str, Any]]:
    """失效屏障自动解除（Owner 2026-12-16 00:45 步骤3）。

    背景：waiting reaper 只覆盖 accepted/waiting 态；以下三类屏障 keep 后若
    owner 永不接管（模型遗忘/会话结束/worker 卡死），屏障残留成死窗——所有
    后续动作被 admission 拒绝：
    (a) rc!=0 且 receipt fail-closed keep → 终态 failed + keep；
    (b) rc==3 starting 超窗 → starting（非终态，accept 拒绝接管）+ keep；
    (c) worker 死于 running 态 → running 永不推进 + keep。

    本函数对「owner 已失效 **且** 物理事实已收敛」的屏障做权威核验后自动
    解除。核验链（全部 AND 才 release；任一环不满足 fail-closed keep）：
      1. 同 operation：barrier.operation_id == action.action_id（记录可读；
         记录缺失/不可读无法核验 → keep，损坏屏障留给 force release）；
      2. owner 失效形态：status ∈ {failed, starting}，或 running 且
         worker_pid 确死且 updated_at 超过 _STALE_PID_GRACE_S 宽限
         （accepted/waiting/succeeded/restarted 等归各自路径管，不动）；
      3. 真实目标代：desired deployment 存在且 deployment_id+generation 与
         action 绑定一致——desired 已前进 = 新动作应经 accept/adopt 路径
         接管（S4b），本路径绝不代答；
      4. 无在途动作：不存在其他非终态 action（排队/运行中动作将自行处理
         屏障，本路径不抢先）；
      5. owner 无活 worker：worker_pid 为 0 或已确认死亡（活 worker = 在途
         副作用，绝不解除）；
      6. 身份+健康：runtime manifest 存在、pid 存活、身份键与 desired 一致
         （manifest_identity_problems 空）、audit write ok——与
         _verify_restart_targets 同判据。**不复用 started_after 判据**：
         stop_failed 类残余（服务从未被停、物理早已收敛）started_at 必然
         早于 action，但屏障纯属残余，应解除；
      7. 服务空闲：_target_idle_state(target=service) == confirmed_idle
         （unconfirmable ≠ idle，fail-closed keep）。

    解除动作 = barriers.release（同 operation 语义，非 force）+ exit audit
    （event=auto_release_orphaned_barrier）。**不改 action 状态、不写
    verify**——真实失败保持 failed（不冒充成功），旧代 desired 前进场景
    根本不进核验链（不存在旧代冒充当前健康）。

    返回 per-service 处置记录供调用方/审计消费。
    """
    results: list[dict[str, Any]] = []
    deployment: ManagedServiceDeployment | None
    try:
        deployment = store.read()
    except (OSError, ValueError):
        deployment = None
    # guard4「其他动作真正在途」集合（R9 subagent_1b125721f833 P1 修复）：
    # 旧实现把所有非终态记录（含 starting / stale-running）无差别计入——
    # rc=3 后 action 置 starting 留在 actions 目录（观察态、永不自行终态化），
    # 集合永非空 → reaper 在首次 rc=3 事件后永久自我失效（fail-closed 安全
    # 但功能死）。新语义=**真正在途**（可能仍有 worker 副作用或即将接管）：
    #   - accepted / waiting_for_requester_exit / waiting_for_idle：排队或
    #     待接管 → 在途（worker 必然将来运行）；
    #   - running：活 worker → 在途；worker 死/0 但 updated_at 未超
    #     _STALE_PID_GRACE_S（或不可读）→ 保守在途（防刚退出未终态化的
    #     重绘空窗误判）；超 grace → stale，不在途（本 reaper 的处置形态）；
    #   - starting / restarted / verify_evidence_ready：worker 已 return 的
    #     记录态 → 不在途；**不忽略全部 starting**——worker 仍活的异常形态
    #     保守在途；
    #   - succeeded / failed：终态 → 不在途。
    # 记录不可读 = 未知 → 保守在途（unknown 不放行，单独记 unreadable）。
    in_flight_others: set[str] = set()
    unreadable_others = False
    for action_path in sorted(store.actions_dir.glob("*.json")):
        try:
            act = ServiceControlAction.from_dict(
                json.loads(action_path.read_text(encoding="utf-8"))
            )
        except (OSError, ValueError):
            unreadable_others = True
            continue
        if act.status in _TERMINAL_ACTION_STATUSES:
            continue
        if act.status in _PRE_RESTART_STATUSES:
            in_flight_others.add(act.action_id)
            continue
        if act.status in _WORKER_RETURNED_ACTION_STATUSES:
            if act.worker_pid > 0 and not _pid_dead(act.worker_pid):
                in_flight_others.add(act.action_id)
            continue
        # running 及未来新增的非终态形态（未知 → 保守）
        if act.worker_pid > 0 and not _pid_dead(act.worker_pid):
            in_flight_others.add(act.action_id)
            continue
        updated_ts = _parse_iso(act.updated_at)
        if updated_ts is None or (
            (system_local_now() - updated_ts).total_seconds()
            <= _STALE_PID_GRACE_S
        ):
            in_flight_others.add(act.action_id)
    for service in sorted(_MANAGED_SERVICES):
        barrier = store.barriers.blocked(service)
        if barrier is None:
            continue

        def _keep(service: str, reason: str) -> None:
            results.append(
                {"service": service, "released": False, "reason": reason}
            )
            _append_exit_audit(
                store,
                {"event": "auto_release_orphaned_barrier_skipped",
                 "service": service, "reason": reason},
            )

        if getattr(barrier, "corrupt", False):
            _keep(service, "corrupt_requires_force")
            continue
        action, readable = _read_action_quietly(store, barrier.operation_id)
        if not readable or action is None:
            _keep(service, "owner_record_missing_or_unreadable")
            continue
        if barrier.operation_id != action.action_id:
            _keep(service, "operation_mismatch")
            continue
        stale_running = False
        if (
            action.status == "running"
            and action.worker_pid > 0
            and _pid_dead(action.worker_pid)
        ):
            updated_ts = _parse_iso(action.updated_at)
            now_dt = system_local_now()
            if updated_ts is not None and (
                now_dt - updated_ts
            ).total_seconds() > _STALE_PID_GRACE_S:
                stale_running = True
        if action.status not in {"failed", "starting"} and not stale_running:
            _keep(service, f"owner_not_orphaned status={action.status}")
            continue
        if (
            deployment is None
            or action.deployment_id != deployment.deployment_id
            or action.deployment_generation != deployment.generation
        ):
            _keep(service, "desired_advanced_or_missing")
            continue
        if unreadable_others:
            # 存在不可读 action 记录 = 未知是否在途 → fail-closed keep。
            _keep(service, "unreadable_action_records")
            continue
        if in_flight_others - {action.action_id}:
            _keep(service, "other_actions_in_flight")
            continue
        if action.worker_pid > 0 and not _pid_dead(action.worker_pid):
            _keep(service, "owner_worker_alive")
            continue
        raw_manifest = _read_runtime_manifest(store, service)
        identity_note = ""
        if raw_manifest is None:
            identity_note = "manifest_missing"
        else:
            problems: list[str] = []
            try:
                pid = int(raw_manifest.get("pid") or 0)
            except (TypeError, ValueError):
                pid = 0
            if not _pid_alive(pid):
                problems.append(f"pid_dead:{pid or 0}")
            if _deployment_kind(deployment) == _ARTIFACT_KIND_WHEEL:
                problems.extend(manifest_identity_problems(raw_manifest, deployment))
            else:
                head = str(raw_manifest.get("git_head") or "")
                if not head:
                    problems.append("git_head_missing")
                elif head != deployment.git_head:
                    problems.append("git_head_mismatch")
            audit = raw_manifest.get("audit_write_health")
            if isinstance(audit, dict) and audit.get("ok") is False:
                problems.append("audit_write_unavailable")
            if problems:
                identity_note = ",".join(problems)
        if identity_note:
            _keep(service, f"identity_unverified {identity_note}")
            continue
        runtime_root = deployment.runtime_root
        idle_state, _idle_probe = _target_idle_state(
            target=service, runtime_root=runtime_root
        )
        if idle_state != "confirmed_idle":
            _keep(service, f"idle_{idle_state}")
            continue
        released = store.barriers.release(service, operation_id=action.action_id)
        _append_exit_audit(
            store,
            {
                "event": "auto_release_orphaned_barrier",
                "service": service,
                "operation_id": action.action_id,
                "action_status": action.status,
                "generation": deployment.generation,
                "released": bool(released),
            },
        )
        results.append(
            {
                "service": service,
                "released": bool(released),
                "reason": "orphaned_barrier_released",
                "operation_id": action.action_id,
                "action_status": action.status,
            }
        )
    return results


def adopt_admission_barrier(
    store: ManagedServiceDeploymentStore,
    *,
    service: str,
    expected_owner: str,
    reason: str,
    evidence: str,
    new_owner: str = "",
    operator: str = "model",
) -> dict[str, Any]:
    """模型侧屏障接管出口（design 2.2.2.3 / L2、§8.3）。

    与 ``accept_restart`` 的自动 adopt 复用同一 registry.adopt；屏障连续
    （原子替换，不产生准入窗口）。owner 不符 → conflict(current_owner)；
    损坏 → corrupt_requires_force。
    """
    service = str(service or "").strip()
    if service not in _MANAGED_SERVICE_SET:
        raise ValueError(f"unsupported service: {service!r}")
    expected_owner = str(expected_owner or "").strip()
    reason = str(reason or "").strip()
    evidence = str(evidence or "").strip()
    if not expected_owner:
        raise ValueError("adopt requires expected_owner")
    if not reason:
        raise ValueError("adopt requires a non-empty reason")
    if not evidence:
        raise ValueError("adopt requires evidence (why the previous owner is no longer valid)")

    current = store.barriers.blocked(service)
    if current is None:
        _append_exit_audit(
            store,
            {"event": "adopt", "service": service, "operator": operator,
             "reason": reason, "evidence": evidence, "already_absent": True},
        )
        return {"adopted": False, "already_absent": True, "service": service}
    if current.corrupt:
        _append_exit_audit(
            store,
            {"event": "adopt_rejected", "service": service, "operator": operator,
             "reason": reason, "corrupt_requires_force": True},
        )
        return {
            "adopted": False,
            "corrupt_requires_force": True,
            "service": service,
            "hint": "损坏屏障无法 adopt；请改用 release(force=true)",
        }
    if current.operation_id != expected_owner:
        _append_exit_audit(
            store,
            {"event": "adopt_rejected", "service": service, "operator": operator,
             "reason": reason, "expected_owner": expected_owner,
             "current_owner": current.operation_id},
        )
        return {
            "adopted": False,
            "conflict": {"current_owner": current.operation_id, "expected_owner": expected_owner},
            "service": service,
        }

    owner_id = str(new_owner or "").strip() or f"svc-adopt-{uuid.uuid4().hex}"
    adopted = store.barriers.adopt(
        service,
        operation_id=owner_id,
        previous_owner=expected_owner,
        reason=reason,
    )
    _append_exit_audit(
        store,
        {"event": "adopt", "service": service, "operator": operator, "reason": reason,
         "evidence": evidence, "previous_owner": expected_owner, "operation_id": owner_id,
         "adopted": bool(adopted)},
    )
    if not adopted:
        return {"adopted": False, "already_absent": True, "service": service}
    return {
        "adopted": True,
        "service": service,
        "previous_owner": expected_owner,
        "operation_id": owner_id,
        "next": "屏障已归本 owner；如需重新发布/重启请继续，或 release 释放",
    }


def record_model_override(
    store: ManagedServiceDeploymentStore,
    *,
    action_id: str,
    gate: str,
    evidence: str,
    evidence_level: str,
    reason: str,
    operator: str = "model",
) -> dict[str, Any]:
    """模型对非物理门禁的举证推进（design 2.2.2.4 / 2.1.3.3 / L3）。

    禁止穿透 physical_impossible / identity_conflict；命中时返回明确拒绝
    理由（不静默）。E3（纯声明）仅可用于非物理 gate。推进后程序**不取消**
    后续证据采集，矛盾事实由 status 并列展示。
    """
    gate = str(gate or "").strip()
    level = str(evidence_level or "").strip().upper()
    evidence = str(evidence or "").strip()
    reason = str(reason or "").strip()
    if level not in {"E1", "E2", "E3"}:
        raise ValueError("evidence_level must be one of E1/E2/E3")
    if not evidence:
        raise ValueError("override requires evidence")
    if not reason:
        raise ValueError("override requires a non-empty reason")

    entry = classify_gate(gate)
    if entry is None:
        return {"accepted": False, "reason": f"unknown gate: {gate!r}"}
    if not entry.override_allowed:
        _append_exit_audit(
            store,
            {"event": "override_rejected", "action_id": action_id, "gate": gate,
             "gate_class": entry.category, "evidence_level": level,
             "operator": operator, "reason": reason},
        )
        return {
            "accepted": False,
            "rejected": {"gate": gate, "class": entry.category, "why": entry.reason},
            "hint": "该门禁属不可穿透的物理/身份边界；请按提示走重新 publish / 物理恢复",
        }

    action = store.read_action(action_id)
    if action is None:
        raise FileNotFoundError(action_id)
    pending = pending_gates_for_action(action)
    if gate not in pending:
        return {
            "accepted": False,
            "reason": f"gate {gate!r} is not currently pending for this action",
            "pending_gates": list(pending),
            "action_status": action.status,
        }

    record = {
        "gate": gate,
        "evidence_level": level,
        "evidence": evidence,
        "reason": reason,
        "operator": operator,
        "ts": _local_now(),
    }
    note = (
        f"model override accepted: gate={gate} level={level}"
        + ("（推论，未机械确证）" if level == "E2" else "")
        + ("（无机械证据）" if level == "E3" else "")
    )
    overrides = [item for item in _load_overrides(action.model_override) if item.get("gate") != gate]
    overrides.append(record)
    updated = _mark_action(
        store,
        action,
        status=action.status,
        detail=note,
        model_override=json.dumps(overrides, ensure_ascii=False, sort_keys=True),
    )
    _append_exit_audit(
        store,
        {"event": "override_accepted", "action_id": action_id, "gate": gate,
         "gate_class": entry.category, "evidence_level": level, "evidence": evidence,
         "operator": operator, "reason": reason, "reason_ref": updated.reason_ref},
    )
    return {
        "accepted": True,
        "action_id": action_id,
        "gate": gate,
        "evidence_level": level,
        "note": "program keeps collecting later evidence; contradictions stay visible in status",
    }


def acknowledge_verify(
    store: ManagedServiceDeploymentStore,
    *,
    action_id: str,
    verdict: str,
    evidence: str,
    reason: str,
    operator: str = "model",
) -> dict[str, Any]:
    """模型对核验证据的裁决（design 2.2.2.5 / L6、L7）。

    - ``accept``: 模型完成判断 → action 置 succeeded；
    - ``reobserve``: 程序重新观测一次并返回新证据（不自动重跑物理脚本）；
    - ``override``: 记录模型不认可程序证据及依据 → failed。
    三种 verdict 均写 append-only 审计。
    """
    verdict = str(verdict or "").strip().lower()
    if verdict not in {"accept", "reobserve", "override"}:
        raise ValueError("verdict must be accept/reobserve/override")
    evidence = str(evidence or "").strip()
    reason = str(reason or "").strip()
    if not evidence:
        raise ValueError("verify_acknowledge requires evidence")
    if not reason:
        raise ValueError("verify_acknowledge requires a non-empty reason")

    action = store.read_action(action_id)
    if action is None:
        raise FileNotFoundError(action_id)
    # L6/N-4（adjudication-20260922 裁定 b）：succeeded 进入可申诉集——
    # confirmed_ok 的程序判终态对模型不再不可翻转；accept 幂等、override 重开
    # 为 failed（屏障按既有转换规则处置，succeeded 起点已释放则保持释放）。
    if action.status not in {
        "running",
        "restarted",
        "verify_evidence_ready",
        "starting",
        "failed",
        "succeeded",
    }:
        return {
            "accepted": False,
            "reason": f"action is not awaiting verify (status={action.status})",
        }

    if verdict == "reobserve":
        deployment = store.read()
        targets = _verify_services_for_target(action.target, deployment)
        is_starting = action.status == "starting"
        # starting 的 updated_at 是 rc=3 记账时刻（晚于服务实际启动），延迟核验
        # 基准必须用 action.created_at；同时启用健康判据（心跳/HTTP/manifest 自洽）。
        observed, summary, healthy = _verify_restart_targets(
            store,
            deployment,
            targets,
            action.created_at if is_starting else action.updated_at,
            action.action_id,
            wait=not is_starting,
            require_health=is_starting,
        )
        if is_starting and observed == "confirmed_ok":
            updated = store.update_action(
                action_id,
                status="succeeded",
                detail=f"model reobserve (starting delayed verification): {summary}",
                verify_evidence=summary,
                verify_verdict=observed,
                auto_verify_receipt=_auto_verify_receipt(
                    action, observed, converged=True, summary=summary
                ),
                expected_action=action,
            )
            _append_exit_audit(
                store,
                {"event": "verify_reobserve", "action_id": action_id, "operator": operator,
                 "reason": reason, "evidence": evidence, "summary_ref": updated.reason_ref,
                 "action_status": updated.status},
            )
            return {
                "accepted": True,
                "action_id": action_id,
                "verdict": verdict,
                "evidence_verdict": observed,
                "evidence": summary,
                "healthy": list(healthy),
                "status": updated.status,
            }
        if is_starting:
            updated = store.update_action(
                action_id,
                status="starting",
                detail=f"model reobserve (starting delayed verification pending): {summary}",
                verify_evidence=summary,
                verify_verdict=observed,
                expected_action=action,
            )
            _append_exit_audit(
                store,
                {"event": "verify_reobserve", "action_id": action_id, "operator": operator,
                 "reason": reason, "evidence": evidence, "summary_ref": updated.reason_ref,
                 "action_status": updated.status},
            )
            return {
                "accepted": True,
                "action_id": action_id,
                "verdict": verdict,
                "evidence_verdict": observed,
                "evidence": summary,
                "healthy": list(healthy),
                "status": updated.status,
            }
        updated = _mark_action(
            store,
            action,
            status="verify_evidence_ready",
            detail=f"model reobserve: {summary}",
            verify_evidence=summary,
            verify_verdict=observed,
        )
        _append_exit_audit(
            store,
            {"event": "verify_reobserve", "action_id": action_id, "operator": operator,
             "reason": reason, "evidence": evidence, "summary_ref": updated.reason_ref},
        )
        return {
            "accepted": True,
            "action_id": action_id,
            "verdict": verdict,
            "evidence_verdict": observed,
            "evidence": summary,
            "healthy": list(healthy),
        }

    # EVO-20260924-8266b693 B：failed 动作的 accept 是"确认已知"，不是改判成功——
    # 物理上该动作仍失败过；置 acknowledged_at 闭合"待确认"投影，状态保持 failed。
    if action.status == "failed" and verdict == "accept" and not action.acknowledged_at:
        updated = _mark_action(
            store,
            action,
            status="failed",
            detail=f"failed acknowledged by model: {reason}",
            verify_evidence=evidence,
            verify_verdict=verdict,
            release_barriers=_barrier_services_for_target(action.target),
            acknowledged_at=_local_now(),
        )
        _append_exit_audit(
            store,
            {"event": "verify_acknowledge", "action_id": action_id, "verdict": verdict,
             "operator": operator, "reason": reason, "evidence": evidence,
             "action_status": updated.status, "acknowledged_at": updated.acknowledged_at},
        )
        return {
            "accepted": True,
            "action_id": action_id,
            "verdict": verdict,
            "status": updated.status,
            "acknowledged_at": updated.acknowledged_at,
        }

    status = "succeeded" if verdict == "accept" else "failed"
    updated = _mark_action(
        store,
        action,
        status=status,
        detail=f"model verify verdict={verdict}: {reason}",
        verify_evidence=evidence,
        verify_verdict=verdict,
        release_barriers=(
            _barrier_services_for_target(action.target) if verdict == "accept" else "keep"
        ),
    )
    _append_exit_audit(
        store,
        {"event": "verify_acknowledge", "action_id": action_id, "verdict": verdict,
         "operator": operator, "reason": reason, "evidence": evidence,
         "action_status": updated.status},
    )
    return {"accepted": True, "action_id": action_id, "verdict": verdict, "status": updated.status}


_OPERATOR_CLI_GUIDANCE: dict[str, str] = {
    "barrier-release": (
        "shell 直连 barrier-release 属操作员应急通道；模型自恢复请用结构化出口 "
        "service_control(action=release|adopt|override)"
    ),
    "barriers": (
        "shell 直连 barriers 属操作员通道；模型请用 service_control(action=status) "
        "读取屏障 owner 与可用出口"
    ),
    "publish": (
        "shell 直连 publish 属操作员通道；模型发布/更新请用 "
        "service_control(action=publish|update)"
    ),
    "worker": (
        "shell 直连 worker 属内部通道，不供模型直接调用；请用 "
        "service_control(action=update|restart)"
    ),
}


def _operator_cli_guidance(subcommand: str) -> str:
    """L1: 围栏消息从"禁止"改为"指向结构化出口"（不静默、不阻断工具调用）。"""
    return _OPERATOR_CLI_GUIDANCE.get(
        subcommand,
        "direct service-control CLI is operator-only; model calls use service_control",
    )


class ManagedServiceMutationGuard:
    """Narrow tool-layer fence around LFL shared-service lifecycle mutations."""

    _PID_SOURCE_MARKERS = (
        "runtime_manifest.web.json",
        "runtime_manifest.feishu.json",
        "runtime_manifest.wecom.json",
        "runtime_manifest.learning.json",
        "feishu_heartbeat.json",
        "wecom_heartbeat.json",
    )

    def __init__(
        self,
        data_dir: str | Path,
        *,
        process_command_reader: Callable[[int], str] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self._process_command_reader = process_command_reader or _read_process_command

    def _live_managed_pids(self) -> dict[int, str]:
        out: dict[int, str] = {}
        runtime = self.data_dir / "runtime"
        for service in _MANAGED_SERVICES:
            path = runtime / f"runtime_manifest.{service}.json"
            if not path.is_file():
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or raw.get("service") != service:
                    continue
                pid = int(raw.get("pid") or 0)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
            if pid <= 0:
                continue
            command = str(self._process_command_reader(pid) or "")
            if _service_command_matches(service, command):
                out[pid] = service
        return out

    @staticmethod
    def _tokens(segment: str) -> list[str]:
        try:
            return shlex.split(segment, posix=True)
        except ValueError:
            return segment.split()

    @staticmethod
    def _core_tokens(tokens: list[str]) -> list[str]:
        """Strip leading env assignments without interpreting shell semantics."""
        if not tokens:
            return []
        idx = 0
        if Path(tokens[0]).name == "env":
            idx = 1
            while idx < len(tokens) and (tokens[idx].startswith("-") or "=" in tokens[idx]):
                idx += 1
        else:
            while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("="):
                key, _, _value = tokens[idx].partition("=")
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                    break
                idx += 1
        return tokens[idx:]

    @staticmethod
    def _unwrap_process_prefix(core: list[str]) -> list[str]:
        """Remove non-semantic process wrappers used around an executable."""
        out = list(core)
        while out and Path(out[0]).name in {"nohup", "command"}:
            out = out[1:]
        return out

    @classmethod
    def _direct_launch_service(cls, core: list[str]) -> str:
        tokens = cls._unwrap_process_prefix(core)
        if len(tokens) < 4:
            return ""
        exe = Path(tokens[0]).name
        if not re.fullmatch(r"python(?:3(?:\.\d+)?)?", exe):
            return ""
        if tokens[1:3] != ["-m", "llm_loop.runtime.launch"]:
            return ""
        service = tokens[3]
        return service if service in _MANAGED_SERVICES else ""

    @classmethod
    def _operator_control_cli(cls, core: list[str]) -> str:
        """Return the direct operator CLI subcommand name, or "" if not one.

        L1（lifecycle_agency）：shell 直连仍是 operator 通道并被围栏拦下，
        但分类已从"禁止"改为"经结构化工具放行"——围栏消息必须指向等价
        的模型结构化出口，而不是只说 operator-only。
        """
        tokens = cls._unwrap_process_prefix(core)
        if len(tokens) < 4:
            return ""
        exe = Path(tokens[0]).name
        if not (
            bool(re.fullmatch(r"python(?:3(?:\.\d+)?)?", exe))
            and tokens[1:3] == ["-m", "llm_loop.runtime.service_control"]
        ):
            return ""
        sub = tokens[3]
        return sub if sub in {"publish", "worker", "barriers", "barrier-release"} else ""

    @staticmethod
    def _restart_script_mutation(core: list[str]) -> bool:
        if not core:
            return False
        exe = Path(core[0]).name
        script_idx = 0
        if exe in {"bash", "sh", "zsh"}:
            if len(core) < 2 or core[1] == "-c":
                return False
            script_idx = 1
        script = Path(core[script_idx]).name
        if script not in {"restart_mirror.sh", "restart_system.sh", "restart_feishu.sh"}:
            return False
        action_idx = script_idx + 1
        if action_idx >= len(core):
            # restart_mirror default is a real Web restart, so an omitted action mutates.
            return script == "restart_mirror.sh"
        return core[action_idx] in {"web", "feishu", "wecom", "learning", "all", "restart", "start", "stop"}

    def _guard_text(
        self,
        text: str,
        managed: Mapping[int, str],
        *,
        depth: int,
    ) -> ManagedServiceGuardDecision | None:
        if depth > 2:
            return None
        segments = _shell_segments(text)
        for segment in segments:
            tokens = self._tokens(segment)
            core = self._core_tokens(tokens)
            if not core:
                continue
            exe = Path(core[0]).name

            if self._restart_script_mutation(core):
                return ManagedServiceGuardDecision(
                    True,
                    "shared Web/Feishu lifecycle must use service_control; generic shell restart is not authoritative",
                    _MANAGED_SERVICES,
                )

            launch_service = self._direct_launch_service(core)
            if launch_service and "--dry-run" not in core:
                return ManagedServiceGuardDecision(
                    True,
                    "direct shared-service launch is not authoritative; use service_control/official deployment",
                    (launch_service,),
                )
            control_cli = self._operator_control_cli(core)
            if control_cli:
                return ManagedServiceGuardDecision(
                    True,
                    _operator_cli_guidance(control_cli),
                    _MANAGED_SERVICES,
                )

            if exe in {"bash", "sh", "zsh"} and "-c" in core and depth < 2:
                idx = core.index("-c")
                if idx + 1 < len(core):
                    nested = self._guard_text(core[idx + 1], managed, depth=depth + 1)
                    if nested is not None:
                        return nested

            if not managed:
                continue
            hit: set[str] = set()
            if exe == "kill" and not _kill_signal_is_probe(core):
                for token in core[1:]:
                    if token.isdigit() and int(token) in managed:
                        hit.add(managed[int(token)])
                low = segment.lower()
                for marker in self._PID_SOURCE_MARKERS:
                    if marker in low:
                        if ".web." in marker:
                            hit.add("web")
                        elif ".feishu." in marker or "feishu_" in marker:
                            hit.add("feishu")
                        elif ".wecom." in marker or "wecom_" in marker:
                            hit.add("wecom")
                        elif ".learning." in marker:
                            hit.add("learning")
                if "lsof" in low and "8903" in low:
                    hit.add("web")
                # kill -SIGNAL -1 targets every process the caller may signal.
                if re.search(r"(?:^|\s)-1(?:\s|$)", segment):
                    hit.update(managed.values())
            elif exe in {"pkill", "killall"}:
                if _kill_signal_is_probe(core):
                    continue
                low = " ".join(core[1:]).lower()
                if "llm_loop.runtime.launch" in low and not any(
                    service in low for service in _MANAGED_SERVICES
                ):
                    hit.update(managed.values())
                for service in _MANAGED_SERVICES:
                    if ("llm_loop" in low or "runtime.launch" in low) and service in low:
                        hit.add(service)
                # Broad Python process kills necessarily include live managed Python services.
                if re.search(r"(?:^|\s)(?:python|python3|python3\.\d+)(?:\s|$)", low):
                    hit.update(managed.values())
            elif exe.startswith("python") and "os.kill" in segment:
                for pid, service in managed.items():
                    match = re.search(rf"os\.kill\(\s*{pid}\s*,\s*([^\)]+)\)", segment)
                    if match and match.group(1).strip() not in {"0", "signal.SIG_0"}:
                        hit.add(service)
            if hit:
                return ManagedServiceGuardDecision(
                    True,
                    "managed shared-service PID mutation is fenced; use service_control with observed deployment generation",
                    tuple(sorted(hit)),
                )
        return None

    def guard(self, command: str) -> ManagedServiceGuardDecision | None:
        text = str(command or "").strip()
        if not text:
            return None
        return self._guard_text(text, self._live_managed_pids(), depth=0)


def _control_subprocess_env(
    *,
    code_root: str,
    runtime_root: str,
    extra: Mapping[str, str] | None = None,
    python_src: str | Path | None = None,
) -> dict[str, str]:
    """Build a deterministic minimal environment for lifecycle-control children.

    Do not inherit the caller/Web process environment: provider keys, credentials,
    FORCE flags, stale config anchors, and sandbox HOME/TMPDIR are not lifecycle
    authority. The official restart script reconstructs service HOME/TMPDIR and
    business configuration from canonical roots.

    ``python_src`` binds which ``llm_loop`` tree Python children import from.
    The detached service-control worker must pass the *controller* code root
    (see ``_control_code_root``); the restart-script child keeps the default
    (desired ``code_root``/src) because the script itself belongs to the
    target deployment.
    """
    account_home = pwd.getpwuid(os.getuid()).pw_dir
    resolved_python_src = Path(python_src) if python_src is not None else Path(code_root) / "src"
    env = {
        "HOME": account_home,
        "PATH": with_git_anchor("/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"),
        "LANG": "C.UTF-8",
        "LFL_WORKSPACE_ROOT": code_root,
        "LFL_RUNTIME_ROOT": runtime_root,
        "PYTHONPATH": str(resolved_python_src),
    }
    # systemctl --user must reach the account's own manager, without inheriting business env.
    user_runtime = Path("/run/user") / str(os.getuid())
    if user_runtime.is_dir() and not user_runtime.is_symlink() and user_runtime.stat().st_uid == os.getuid():
        env["XDG_RUNTIME_DIR"] = str(user_runtime)
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + str(user_runtime / "bus")
    if extra:
        env.update({str(key): str(value) for key, value in extra.items()})
    return env


def _control_code_root() -> Path:
    """Code root of the *currently executing* control plane.

    The detached service-control worker must run the control-plane code that
    dispatched it, never the code of the desired deployment target: rolling
    back to a tree that predates this module must not make the worker
    execute the old controller (P0-A.1). A layout that does not look like a
    repository checkout (e.g. a site-packages install) fails closed here
    instead of silently binding to an unrelated root.
    """
    root = Path(__file__).resolve().parents[3]
    if not (root / "src" / "llm_loop").is_dir():
        raise RuntimeError(
            f"control code root sanity check failed: {root}/src/llm_loop not found; "
            "refusing to spawn worker from an unrecognized layout"
        )
    return root


def build_restart_plan(
    action: ServiceControlAction,
    deployment: ManagedServiceDeployment,
) -> RestartPlan:
    if action.action != "restart":
        raise ValueError(f"unsupported action: {action.action}")
    if action.deployment_id != deployment.deployment_id:
        raise DeploymentGenerationConflictError("action deployment_id no longer matches desired deployment")
    if action.deployment_generation != deployment.generation:
        raise DeploymentGenerationConflictError("action deployment generation is stale")
    if _deployment_kind(deployment) == _ARTIFACT_KIND_WHEEL:
        if action.target not in {"web", "feishu", "learning", "all"}:
            raise ValueError("wheel restart supports web, feishu, learning, all")
        return RestartPlan(
            argv=(str(Path(deployment.release_dir) / "venv/bin/python"), "-m",
                  "llm_loop.runtime.wheel_service", "--lfl-home", deployment.runtime_root,
                  "--target", action.target),
            cwd=deployment.runtime_root,
            env={"LFL_RESTART_CODE_ROOT": "", "LFL_RESTART_RUNTIME_ROOT": deployment.runtime_root,
                 "LFL_RESTART_ACTION_ID": action.action_id, "PYTHONPATH": ""},
        )
    script = Path(deployment.code_root) / "scripts" / "restart_mirror.sh"
    return RestartPlan(
        argv=("/bin/bash", str(script), action.target),
        cwd=deployment.runtime_root,
        env={
            "LFL_RESTART_CODE_ROOT": deployment.code_root,
            "LFL_RESTART_RUNTIME_ROOT": deployment.runtime_root,
            # lifecycle_agency L5: 回执身份绑定——脚本回执透传本 action_id，
            # worker 只接受同 id 的回执（替代时间窗口启发式）。
            "LFL_RESTART_ACTION_ID": action.action_id,
            # R1 §6: 单源路径契约注入，脚本侧 RECEIPT_JSON 消费同一值
            "LFL_RESTART_RECEIPT_REL": _RESTART_RECEIPT_REL,
            # R4: 受控路径的两个根都来自 deployment（显式值），预检的
            # T0-A3 来源判定据此放行，不依赖 ambient 环境卫生。
            "LFL_RESTART_CODE_ROOT_CONFIRMED": "1",
            "LFL_RESTART_RUNTIME_ROOT_CONFIRMED": "1",
            "RESTART_WAIT_IDLE": "1",
        },
    )


def _controller_python_src() -> Path:
    module = Path(__file__).resolve().parents[1] / "__init__.py"
    installed = installed_identity(module)
    return Path(installed["package_root"]).parent if installed else _control_code_root() / "src"


def spawn_service_control_worker(store: ManagedServiceDeploymentStore, action_id: str) -> None:
    action = store.read_action(action_id)
    deployment = store.read()
    if action is None or deployment is None:
        raise RuntimeError("service-control action/deployment missing before worker spawn")
    build_restart_plan(action, deployment)  # stale binding fails before spawn
    log_path = Path(deployment.runtime_root) / "data" / "service-control-worker.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = _control_subprocess_env(
        code_root=deployment.code_root,
        runtime_root=deployment.runtime_root,
        python_src=_controller_python_src(),
    )
    if _deployment_kind(deployment) == _ARTIFACT_KIND_WHEEL:
        argv = ["systemd-run", "--user", "--collect", "--quiet",
                "--unit=lfl-control-" + action_id, "--property=Type=exec",
                "--property=StandardOutput=append:" + str(log_path),
                "--property=StandardError=inherit", "/usr/bin/env", "-i",
                *(key + "=" + value for key, value in env.items()),
                sys.executable, "-m", "llm_loop.runtime.service_control", "worker",
                "--data-dir", str(store.data_dir), "--action-id", action_id]
        subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       check=True, timeout=30)
        return
    stream = log_path.open("a", encoding="utf-8")
    try:
        subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            [
                sys.executable,
                "-m",
                "llm_loop.runtime.service_control",
                "worker",
                "--data-dir",
                str(store.data_dir),
                "--action-id",
                action_id,
            ],
            cwd=deployment.runtime_root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        stream.close()


def _interpret_idle_probe(probe: str | bool) -> tuple[str, str]:
    """把 busy_probe 返回值归一为三态（L22）。

    bool: True=confirmed_busy / False=confirmed_idle；字符串按前缀识别；未知
    自由文本仍按 busy（fail-closed，仅延长等待，不构成不可逆门禁）。
    """
    if isinstance(probe, bool):
        return ("confirmed_busy", "") if probe else ("confirmed_idle", "")
    text = str(probe or "")
    if not text:
        return "confirmed_idle", ""
    if text.startswith("confirmed_busy"):
        return "confirmed_busy", text
    if text.startswith("unconfirmable"):
        return "unconfirmable", text
    if text.startswith("confirmed_idle"):
        return "confirmed_idle", text
    return "confirmed_busy", text


_FEISHU_WATCHDOG_POLL_S = 30.0  # 与 bridge._WATCHDOG_POLL_S 对齐：心跳写周期（30s/次）
# M2-2: 心跳“明确 stale”门槛 = 2 个 watchdog 周期无心跳写。生产根因
# （pre-v0.6.51-gen13 备份复原）：桥 crash 后心跳冻结在 processing 态，
# _target_idle_state 永远 confirmed_busy，waiting_for_idle 假忙死锁。
_FEISHU_HEARTBEAT_STALE_S = 2 * _FEISHU_WATCHDOG_POLL_S
_FEISHU_CLOCK_TOLERANCE_S = 1.0  # 浮点心跳 ts 与秒精度 ISO 补偿时点之间的可比容差
_FEISHU_HISTORY_MIN_ROWS = 3  # 连续快照稳定性门槛（≥2-3 个周期同值）
_FEISHU_HISTORY_TAIL_BYTES = 8192  # 只读尾窗（心跳行 ~600B，覆盖 13 行）
# 相邻 history 行 ts 上界：bridge 每 poll 周期写一行，正常间隔 ≈30s；
# 挂钟暂停/调度抖动容差后超过 2 周期+容差即视为快照链断裂（fail-closed busy）。
_FEISHU_HISTORY_GAP_TOLERANCE_S = 5.0
_FEISHU_HISTORY_MAX_GAP_S = 2 * _FEISHU_WATCHDOG_POLL_S + _FEISHU_HISTORY_GAP_TOLERANCE_S


def _feishu_history_snapshots_stable(
    heartbeat: Mapping[str, Any], *, runtime_root: str
) -> tuple[bool, str]:
    """心跳 history 连续快照稳定性核对（M2-2 证据链第 6 环，fail-closed）.

    只读 ``data/feishu_heartbeat_history.jsonl`` 尾部，要求最近
    ``_FEISHU_HISTORY_MIN_ROWS`` 条连续快照与主心跳在 pid / processing_msg_id /
    queue_depth(=0，显式 int 严格校验) / last_message_ts / processing_since 上
    逐条一致；且每行 ts 为有限正数、严格递增、相邻间隔 ≤ 2×watchdog 周期+容差，
    最新一条 ts 与主心跳 ts 精确一致（bridge._write_heartbeat 同一 payload 先写
    主文件再 append history）。3 条同值连续快照 ≈ processing 态已冻结 ≥2 个
    watchdog 周期（~60s），收紧“入队发生在两次心跳写之间”的观察竞态；不引入新状态库。

    无 history / 不足 3 行 / 尾部不可读 / 任一行损坏或字段不一致 / ts 链异常
    → (False, tag)。
    """
    path = Path(runtime_root) / "data" / "feishu_heartbeat_history.jsonl"
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - _FEISHU_HISTORY_TAIL_BYTES))
            chunk = f.read()
    except OSError:
        return False, "history_unreadable"
    try:
        text = chunk.decode("utf-8")
    except UnicodeDecodeError:
        return False, "history_unreadable"
    lines = [line for line in text.splitlines() if line.strip()]
    if size > _FEISHU_HISTORY_TAIL_BYTES and lines:
        lines = lines[1:]  # 尾窗首行可能被截断，整行丢弃
    if len(lines) < _FEISHU_HISTORY_MIN_ROWS:
        return False, "history_insufficient"
    pid = heartbeat.get("pid")
    processing = str(heartbeat.get("processing_msg_id") or "")
    last_message_ts = heartbeat.get("last_message_ts")
    processing_since = heartbeat.get("processing_since")
    hb_ts = _epoch_or_none(heartbeat.get("ts"))
    if hb_ts is None or hb_ts <= 0:
        # 顶层与 stale helper 已验证过 ts；此处防御性再验，供下方最新行一致性比对
        return False, "heartbeat_ts_invalid"
    rows: list[dict[str, Any]] = []
    for line in lines[-_FEISHU_HISTORY_MIN_ROWS:]:
        try:
            row = json.loads(line)
        except ValueError:
            return False, "history_row_malformed"
        if not isinstance(row, dict):
            return False, "history_row_malformed"
        rows.append(row)
    # (a) 字段逐条一致（queue_depth 显式 int 严格校验——M2-2 P1-A 反例 A 路径）
    for row in rows:
        if row.get("pid") != pid or str(row.get("processing_msg_id") or "") != processing:
            return False, "history_state_changed"
        row_queue_depth = _queue_depth_or_invalid(row.get("queue_depth"))
        if row_queue_depth is None:
            return False, "history_queue_depth_invalid"
        if row_queue_depth != 0:
            return False, "history_state_changed"
        if row.get("last_message_ts") != last_message_ts:
            return False, "history_state_changed"
        if row.get("processing_since") != processing_since:
            return False, "history_state_changed"
    # (b) ts 链：每行有限正数、严格递增、相邻间隔 ≤ 2×watchdog 周期+容差
    prev_ts: float | None = None
    row_ts_values: list[float] = []
    for row in rows:
        row_ts = _epoch_or_none(row.get("ts"))
        if row_ts is None or row_ts <= 0:
            return False, "history_ts_invalid"
        if prev_ts is not None:
            if row_ts <= prev_ts:
                return False, "history_ts_not_monotonic"
            if row_ts - prev_ts > _FEISHU_HISTORY_MAX_GAP_S:
                return False, "history_gap_too_large"
        prev_ts = row_ts
        row_ts_values.append(row_ts)
    # (c) 最新行 ts 与主心跳 ts 精确一致（同一 payload 先写主文件再 append history）
    if row_ts_values[-1] != hb_ts:
        return False, "history_latest_mismatch"
    return True, ""


def _epoch_or_none(value: Any) -> float | None:
    """心跳数值字段严格取值：非（非 bool 的 int/float）或非有限值（NaN/±Inf）→ None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    epoch = float(value)
    if not math.isfinite(epoch):
        return None
    return epoch


def _queue_depth_or_invalid(value: Any) -> int | None:
    """queue_depth 严格校验：仅接受显式精确 int（非 bool/str/float）且 >=0，否则 None.

    缺失/None/空串/字符串数字/float/bool/负数/非数一律 None（无效 → busy），
    不得做 ``int(value or 0)`` 式静默归零——静默归零会把"写坏的心跳"判成 idle。
    """
    if type(value) is not int or value < 0:  # noqa: E721 - 精确类型匹配，bool 必须排除
        return None
    return value


def _feishu_stale_processing_recovered(
    heartbeat: Mapping[str, Any], *, runtime_root: str
) -> tuple[bool, str]:
    """stale-processing 心跳只读证据链（M2-2；全部成立才允许按非忙碌推进）.

    生产根因（pre-v0.6.51-gen13 备份复原，不含消息正文）：桥进程已 crash 且已
    为**同一精确 msg_id** 落盘 crash 补偿，但心跳冻结在 processing_msg_id 非空 →
    旧行为下 _target_idle_state 永远 confirmed_busy，waiting_for_idle 假忙死锁。
    仅在以下证据链完整时认定该 processing 态已被持久补偿覆盖、桥确已死亡且无
    后续入队迹象：

    1. queue_depth 精确为 0（>0 一律忙碌）；
    2. pid 明确死亡：os.kill(pid, 0) → ProcessLookupError(ESRCH)。存活（含
       PID 复用）/PermissionError/其他异常/非法 pid → 忙碌（保守）；
    3. 心跳明确 stale：now - ts ≥ 2×watchdog 周期（60s）；未来/缺失/不可
       解析 → 忙碌；
    4. processing_since 与 last_message_ts 均有效，且 last_message_ts ≤
       processing_since + 1s（有后续入队迹象 → 忙碌）；
    5. 存在同一精确 msg_id 的持久补偿记录（receive_id/reply_type/cause 结构
       合法、interrupted_at 可解析且不早于 processing_since）——经纯只读
       read_only_compensation_records 读取，绝不触发 CompensationStore.read_all
       的迁移/删除写副作用；
    6. history 连续快照稳定性（_feishu_history_snapshots_stable，fail-closed）。

    任何一环不足 → (False, tag)，调用方必须保持 confirmed_busy：本场景**不得**
    以 unconfirmable 绕过门禁（_wait_for 把 unconfirmable 当非忙碌推进）。

    Returns:
        (True, "")：证据链完整，该 processing 态不构成忙碌；
        (False, tag)：机器可读失败标签（审计/排障用）。
    """
    # (1) queue_depth 精确为 0（矩阵 E：>0 一律忙碌）；严格校验——缺失/None/
    # 字符串/float/bool/负数一律无效（M2-2 P1-A：不得 int(value or 0) 静默归零）
    queue_depth = _queue_depth_or_invalid(heartbeat.get("queue_depth"))
    if queue_depth is None:
        return False, "queue_depth_invalid"
    if queue_depth != 0:
        return False, "queue_nonzero"

    # (2) PID 明确死亡
    pid = heartbeat.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False, "pid_invalid"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:  # ESRCH：进程确定不存在
        pass
    except (PermissionError, OverflowError, OSError):
        return False, "pid_alive_or_unknown"
    else:
        # kill(0) 成功 = 进程存在（含 PID 复用被新进程占用）→ 保守视为存活
        return False, "pid_alive_or_unknown"

    # (3) 心跳明确 stale（未来/缺失/不可解析 → 忙碌）
    hb_ts = _epoch_or_none(heartbeat.get("ts"))
    now = time.time()
    if hb_ts is None or hb_ts <= 0 or hb_ts > now + _FEISHU_CLOCK_TOLERANCE_S:
        return False, "heartbeat_ts_invalid"
    if now - hb_ts < _FEISHU_HEARTBEAT_STALE_S:
        return False, "heartbeat_fresh"

    # (4) 无后续入队迹象（字段无效/入队晚于 processing 开始 → 忙碌）
    processing_since = _epoch_or_none(heartbeat.get("processing_since"))
    last_message_ts = _epoch_or_none(heartbeat.get("last_message_ts"))
    if (
        processing_since is None
        or processing_since <= 0
        or last_message_ts is None
        or last_message_ts <= 0
    ):
        return False, "processing_clock_invalid"
    if last_message_ts > processing_since + _FEISHU_CLOCK_TOLERANCE_S:
        return False, "subsequent_message"

    # (5) 同一精确 msg_id 的持久补偿（纯只读；M2-2 架构边偿还：解析事实在
    #     kernel 侧 llm_loop.runtime.feishu_compensation_reader，capability 层
    #     llm_loop.feishu.compensation 包装为原 dataclass）
    records = read_compensation_records(runtime_root)
    if records is None:
        return False, "compensation_unreadable"
    processing = str(heartbeat.get("processing_msg_id") or "")
    matched = [rec for rec in records if rec.msg_id and rec.msg_id == processing]
    if not matched:
        return False, "compensation_missing"
    for rec in matched:
        try:
            interrupted_at = datetime.fromisoformat(rec.interrupted_at)
        except ValueError:
            continue
        if interrupted_at.tzinfo is None:
            interrupted_at = interrupted_at.astimezone()  # naive 按宿主本地时区解释（与写入端同源）
        # interrupted_at 写出为秒精度（截断），允许 1s 容差
        if interrupted_at.timestamp() >= processing_since - _FEISHU_CLOCK_TOLERANCE_S:
            break
    else:
        return False, "compensation_time_invalid"

    # (6) history 连续快照稳定性（fail-closed）
    stable, tag = _feishu_history_snapshots_stable(heartbeat, runtime_root=runtime_root)
    if not stable:
        return False, tag
    return True, ""


def _target_idle_state(*, target: str, runtime_root: str, data_dir: str | Path | None = None, display_learning_probe: Callable[[Path], str | None] | None = None) -> tuple[str, str]:
    """L22: 目标空闲三态 ``confirmed_busy`` / ``confirmed_idle`` / ``unconfirmable``.

    feishu/wecom/all 要求桥 heartbeat 空闲（processing_msg_id 空 且 queue_depth
    为 0——两桥心跳字段同名同义）；web/all 要求无机械持有的前台 run lock；
    learning/all 要求消费端无在飞 journal job（缺口②：持锁 + admitted/
    started 在飞才 busy，进程死亡的 started 残留不阻塞，由 post-crash
    reconcile 重跑）。

    "无法确认"≠"忙碌"：探测能力不足（heartbeat 缺失、目录不可读）只作如实
    事实披露，不再被程序等同为 busy 而锁死模型行动空间。

    M2-2（feishu stale-processing）：feishu heartbeat 的 processing_msg_id
    非空不再无条件视为忙碌；仅当 stale 证据链完整（pid 确死 + 心跳 stale
    ≥60s + 无后续入队迹象 + 同 msg_id 精确补偿 + history 快照稳定，见
    _feishu_stale_processing_recovered）时按非忙碌放行，证据不足一律
    confirmed_busy（不得以 unconfirmable 绕过 waiting_for_idle 门禁）。
    """
    data_root = Path(data_dir) if data_dir is not None else Path(runtime_root) / "data"
    reasons: list[str] = []
    unconfirmable: list[str] = []
    if target in {"feishu", "all"}:
        heartbeat_path = Path(runtime_root) / "data" / "feishu_heartbeat.json"
        try:
            heartbeat = json.loads(heartbeat_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            heartbeat = None
            unconfirmable.append("feishu heartbeat 缺失，无法确认飞书桥空闲")
        except (OSError, ValueError) as exc:
            heartbeat = None
            unconfirmable.append(f"feishu heartbeat 不可解析: {type(exc).__name__}")
        if isinstance(heartbeat, dict):
            processing = str(heartbeat.get("processing_msg_id") or "")
            queue_depth = _queue_depth_or_invalid(heartbeat.get("queue_depth"))
            if queue_depth is None:
                # M2-2 P1-A fail-closed：queue_depth 缺失/None/字符串/float/bool/
                # 负数/非数 = 心跳写坏 → 一律 confirmed_busy，不得静默归零、不抛异常
                reasons.append(
                    "feishu busy: queue_depth="
                    f"{heartbeat.get('queue_depth')!r} 无效（须显式 int>=0）"
                )
            elif processing or queue_depth > 0:
                reason = f"feishu busy: processing={processing!r} queue_depth={queue_depth}"
                if processing and queue_depth == 0:
                    recovered, tag = _feishu_stale_processing_recovered(
                        heartbeat, runtime_root=runtime_root
                    )
                    if recovered:
                        logger.info(
                            "feishu stale-processing 按持久补偿证据放行（假忙解除）:"
                            " pid=%s msg_id=%s",
                            heartbeat.get("pid"),
                            processing,
                        )
                        reason = ""
                    else:
                        reason += f"（stale-processing 证据不足: {tag}）"
                if reason:
                    reasons.append(reason)
    if target in {"wecom", "all"}:
        # 判定口径与 feishu 分支对齐：wecom 心跳由桥的独立心跳线程写
        # （data/wecom_heartbeat.json），字段 processing_msg_id/queue_depth
        # 与飞书心跳同名同义（真实值：worker 处理中标识 / 待处理队列深度）。
        heartbeat_path = Path(runtime_root) / "data" / "wecom_heartbeat.json"
        try:
            heartbeat = json.loads(heartbeat_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            heartbeat = None
            unconfirmable.append("wecom heartbeat 缺失，无法确认企微桥空闲")
        except (OSError, ValueError) as exc:
            heartbeat = None
            unconfirmable.append(f"wecom heartbeat 不可解析: {type(exc).__name__}")
        if isinstance(heartbeat, dict):
            processing = str(heartbeat.get("processing_msg_id") or "")
            queue_depth = int(heartbeat.get("queue_depth") or 0)
            if processing or queue_depth > 0:
                reasons.append(
                    f"wecom busy: processing={processing!r} queue_depth={queue_depth}"
                )
    if target in {"web", "all"}:
        sessions_dir = data_root / "sessions"
        held = active_run_locks(sessions_dir)
        if held:
            reasons.append(f"active run locks: {len(held)}")
    if target in {"learning", "all"}:
        probe = display_learning_probe or learning_busy_reason
        learning_reason = probe(data_root / "sessions")
        if learning_reason:
            reasons.append(learning_reason)
    cli_mutations = active_run_locks(data_root / "runtime" / "cli-mutations")
    if cli_mutations:
        reasons.append(f"active CLI mutations: {len(cli_mutations)}")
    if reasons:
        return "confirmed_busy", "confirmed_busy: " + "; ".join(reasons)
    if unconfirmable:
        return "unconfirmable", "unconfirmable: " + "; ".join(unconfirmable)
    return "confirmed_idle", "confirmed_idle"


def _target_busy_reason(*, target: str, runtime_root: str) -> str:
    """兼容只读视图：返回**明确**忙碌理由（空串=非明确忙碌）.

    新代码路径应使用 ``_target_idle_state``（保留三态信息）；本函数仅为只读
    证据与既有调用方保留，不参与 worker 门禁判定。
    """
    state, detail = _target_idle_state(target=target, runtime_root=runtime_root)
    return detail if state == "confirmed_busy" else ""


def _target_idle_probe(*, target: str, runtime_root: str, data_dir: str | Path | None = None) -> str:
    """busy_probe 形态的空闲探针：返回以三态前缀开头的如实事实串."""
    return _target_idle_state(target=target, runtime_root=runtime_root, data_dir=data_dir)[1]


def _requester_run_active(sessions_dir: Path, requester_session_id: str) -> bool:
    """True while the requester session's whole-run lease is still held."""
    if not requester_session_id:
        return False
    wanted = f"{requester_session_id}.run.lock"
    return any(path.name == wanted for path in active_run_locks(sessions_dir))


def _mark_action(
    store: ManagedServiceDeploymentStore,
    action: ServiceControlAction,
    *,
    status: str,
    detail: str = "",
    release_barriers: str | tuple[str, ...] | None = None,
    stage_fact: str | None = None,
    verify_evidence: str | None = None,
    verify_verdict: str | None = None,
    model_override: str | None = None,
    next_step: str | None = None,
    acknowledged_at: str | None = None,
    auto_verify_receipt: str | None = None,
) -> ServiceControlAction:
    with store.lease():
        detail_text, reason_ref = _transition_detail(store, action, status, detail)
        updated = dataclasses.replace(
            action,
            status=status,  # type: ignore[arg-type]
            updated_at=_local_now(),
            detail=detail_text,
            reason_ref=reason_ref,
            stage_fact=action.stage_fact if stage_fact is None else stage_fact,
            verify_evidence=(
                action.verify_evidence if verify_evidence is None else verify_evidence
            ),
            verify_verdict=(
                action.verify_verdict if verify_verdict is None else verify_verdict
            ),
            model_override=(
                action.model_override if model_override is None else model_override
            ),
            auto_verify_receipt=(
                action.auto_verify_receipt
                if auto_verify_receipt is None
                else auto_verify_receipt
            ),
            next_step=action.next_step if next_step is None else next_step,
            acknowledged_at=(
                action.acknowledged_at if acknowledged_at is None else acknowledged_at
            ),
        )
        store._write_action_unlocked(updated)
        _release_barriers_for_transition(
            store,
            previous=action,
            updated=updated,
            release_barriers=release_barriers,
        )
        _emit_terminal_event(store, updated)
        return updated


def _release_barriers_for_transition(
    store: ManagedServiceDeploymentStore,
    *,
    previous: ServiceControlAction,
    updated: ServiceControlAction,
    release_barriers: str | tuple[str, ...] | None = None,
) -> None:
    """§8.3 barrier lifecycle on state transitions (single policy point).

    release_barriers:
    - None: infer from the transition.  Terminal statuses release when the
      transition proves no physical side effects started (accepted/waiting →
      failed, anything → succeeded).  running → failed keeps barriers
      fail-closed: stops may have happened and the affected services must
      stay "affected and not recovered" until an operator or a follow-up
      operation handles them.
    - "keep": never release (physical restart already ran and failed).
    - tuple[str, ...]: release exactly these services (per-service verify
      verdicts) and keep the rest.
    """
    if updated.status not in {"succeeded", "failed"}:
        return
    if release_barriers == "keep":
        return
    if release_barriers is None:
        if updated.status == "failed" and previous.status == "running":
            return
        services: tuple[str, ...] = _barrier_services_for_target(updated.target)
    else:
        services = tuple(release_barriers)
    for service in services:
        store.barriers.release(service, operation_id=updated.action_id)


def _consume_restart_failure_receipt(
    runtime_root: str | Path,
    *,
    target: str,
    rc: int,
    action_id: str,
    action_created_at: str = "",
    script_output_tail: str = "",
) -> tuple[bool, str]:
    """L4/L5: rc!=0 后按回执的结构化身份 + stage_fact 判定屏障命运。

    归属判定由 ``action_id`` 身份绑定完成（L5，替代时间窗口+rc+scope+marker
    的组合启发式）；零副作用判定由脚本产出的 ``stage_fact`` 完成（L4，替代
    detail 文本白名单）。``stage_fact == not_started`` 即证明本次失败发生在
    任何 ``_stop_*`` 之前，可释放屏障；其余（已进入停止阶段、无回执、解析失败、
    身份不符、旧回执无结构化事实）一律 fail-closed keep。note 进 durable
    action 记录供审计。

    陈旧性判定（2026-09-24 13:4x 实证）：脚本在写回执前崩溃（如 set -u
    unbound 秒退）时磁盘残留的是**上一次动作**的回执——action_id 必然不符，
    但报"身份不符"会把真因（脚本 stderr）吞掉。回执 ts 早于本次 action
    创建时间 → 报 stale_receipt 并附脚本输出尾部；陈旧回执不能证明本次
    零副作用，仍 fail-closed keep。
    """
    path = Path(runtime_root).joinpath(*_RESTART_RECEIPT_REL.split("/"))
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return False, "absent"
    try:
        rec = json.loads(raw)
    except ValueError:
        return False, "unparseable"
    if not isinstance(rec, dict):
        return False, "schema"
    if not isinstance(rec.get("action"), str) or rec["action"] != target:
        return False, f"scope={rec.get('action')!r}"
    if action_created_at:
        try:
            rec_ts = datetime.fromisoformat(str(rec.get("ts") or ""))
            action_ts = datetime.fromisoformat(action_created_at)
        except ValueError:
            rec_ts = action_ts = None  # ts 缺失/不可解析 → 走 action_id 身份判定
        # 同秒截断容忍（2026-12-16 diag 实证）：生产回执 ts 是 timespec="seconds"
        # （秒级截断），action created_at 是微秒级——同一秒内创建动作+脚本写
        # 回执时，截断的 rec_ts 必然"早于"微秒 created_at，但不构成陈旧证据
        # （可能就是本次所写）。仅当回执严格早于动作创建的整秒才算陈旧。
        if (
            rec_ts is not None
            and action_ts is not None
            and rec_ts.timestamp() < action_ts.replace(microsecond=0).timestamp()
        ):
            stripped = script_output_tail.strip()
            tail = stripped.splitlines()[-1][:160] if stripped else ""
            return False, (
                f"stale_receipt ts={rec.get('ts')}（早于本次动作 {action_created_at}；"
                f"非本次所写，脚本可能早崩）{'; 脚本尾部: ' + tail if tail else ''}"
            )
    rec_action_id = str(rec.get("action_id") or "")
    if action_id and rec_action_id != action_id:
        return False, f"action_id_mismatch rec={rec_action_id!r}"
    try:
        rec_rc = int(rec["rc"])
    except (KeyError, TypeError, ValueError):
        return False, "schema(rc)"
    if rec_rc != rc:
        return False, f"rc={rec_rc}!={rc}"
    stage_fact = str(rec.get("stage_fact") or "")
    if stage_fact == "not_started":
        return True, "stage_fact=not_started"
    if not stage_fact:
        detail = str(rec.get("detail") or "")
        return False, f"stage_fact_absent detail={detail[:80]!r}"
    return False, f"stage_fact={stage_fact}"


def _consume_starting_receipt_per_service(
    runtime_root: str | os.PathLike[str],
    *,
    target: str,
    rc: int,
    action_id: str,
    action_created_at: str = "",
) -> dict[str, int]:
    """rc==3（starting 超窗）时消费回执的 per-service coverage。

    Owner 2026-12-16 00:45 步骤2「服务粒度恢复」：all 目标下部分服务 starting
    不应拖拽全部屏障。回执 detail 由 restart_mirror.sh all 分支写入形如
    ``web_rc=0 feishu_rc=3 ...`` 的覆盖表；本函数做与
    ``_consume_restart_failure_receipt`` 完全同判据的身份校验
    （scope/action_id/陈旧 ts/rc 一致），不一致一律返回空 dict（不可信 →
    调用方 keep 全体，绝不按不可信凭据释放任何屏障）。可信时解析覆盖表
    （服务名必须是受管服务，忽略未知键），返回 ``{service: rc}``；
    空 dict 表示无可信 coverage（单服务旧回执 / 校验失败）。
    """
    path = Path(runtime_root).joinpath(*_RESTART_RECEIPT_REL.split("/"))
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        rec = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(rec, dict):
        return {}
    if not isinstance(rec.get("action"), str) or rec["action"] != target:
        return {}
    if action_created_at:
        try:
            rec_ts = datetime.fromisoformat(str(rec.get("ts") or ""))
            action_ts = datetime.fromisoformat(action_created_at)
        except ValueError:
            rec_ts = action_ts = None
        if (
            rec_ts is not None
            and action_ts is not None
            # 同秒截断容忍：与 _consume_restart_failure_receipt 同判据
            # （生产回执 ts 为秒级截断，见其注释）。
            and rec_ts.timestamp() < action_ts.replace(microsecond=0).timestamp()
        ):
            return {}
    rec_action_id = str(rec.get("action_id") or "")
    if action_id and rec_action_id != action_id:
        return {}
    try:
        rec_rc = int(rec["rc"])
    except (KeyError, TypeError, ValueError):
        return {}
    if rec_rc != rc:
        return {}
    detail = str(rec.get("detail") or "")
    coverage: dict[str, int] = {}
    for match in re.finditer(r"(\w+)_rc=(\d+)", detail):
        service = match.group(1)
        if service not in _MANAGED_SERVICES:
            continue
        coverage[service] = int(match.group(2))
    return coverage



def _read_action_quietly(
    store: ManagedServiceDeploymentStore, action_id: str
) -> tuple[ServiceControlAction | None, bool]:
    """三态读 action（B，2026-10-14）：``(record, readable)``。

    readable=False 表示读异常（IO/corrupt）——异常≠缺失，不据此废弃健康
    action，也不用旧对象续写；readable=True 且 record=None 表示记录已被
    外部移除。
    """
    try:
        return store.read_action(action_id), True
    except (OSError, ValueError):
        return None, False


def _waiting_supersede_reason(
    store: ManagedServiceDeploymentStore, action: ServiceControlAction
) -> str | None:
    """B：等待循环的 desired 绑定核验；返回废弃原因（None=继续等待）。

    与 Phase3 lease 内复检同判据（deployment_id+generation 双重复核），
    区别仅在时机：等待零物理副作用，desired 前进的第一时间即可废弃。
    读异常≠缺失：desired 记录不可读时返回 None（继续轮询），防 IO 瞬断
    或损坏误杀健康 action；记录缺失（None）则受理时的绑定永远无法满足，
    同样废弃。
    """
    try:
        deployment = store.read()
    except (OSError, ValueError):
        return None
    if deployment is None:
        return "desired deployment record missing while waiting"
    if (
        deployment.deployment_id != action.deployment_id
        or deployment.generation != action.deployment_generation
    ):
        return (
            "desired deployment advanced while waiting: "
            f"bound_generation={action.deployment_generation} "
            f"current_generation={deployment.generation}"
        )
    return None


def _supersede_waiting_action(
    store: ManagedServiceDeploymentStore, action_id: str, reason: str
) -> None:
    """B：把等待中的 action 经标准写路径置 failed（superseded）。

    走 update_action（lease 内 fresh 重读 + §8.3 屏障释放钩子 + 终态事
    件），不绕过写路径裸写。前置三态读仅允许在 accepted/waiting 态废弃；
    已被 reaper 等先行关闭则不写——废弃与回收幂等收敛，不复活终态。
    废弃失败保持现状：等待零副作用，reaper（含 accepted 覆盖）兜底回收，
    不在此重试。
    """
    try:
        current, readable = _read_action_quietly(store, action_id)
        if not readable or current is None:
            return
        if current.status not in {
            "accepted",
            "waiting_for_requester_exit",
            "waiting_for_idle",
        }:
            return
        store.update_action(
            action_id,
            status="failed",
            detail=f"superseded while waiting: {reason}",
        )
    except (OSError, ValueError, RuntimeError):
        return


def _wait_for(
    store: ManagedServiceDeploymentStore,
    action: ServiceControlAction,
    *,
    status: str,
    busy_probe: Callable[[], str | bool],
    poll_s: float,
    timeout_s: float,
    timeout_detail: str,
    gate: str = "",
) -> bool:
    """Poll a busy probe while holding no lifecycle lease.

    等待仍是 fail-closed 超时兜底，但不再是唯一出路（L3）：模型可在等待
    期间经 ``service_control(action=override, gate=...)`` 附证据推进，本循环
    非阻塞读取 action 上的 ``model_override`` 字段后按分级放行。
    """
    # B（2026-10-14 终审）：入口 fresh 重读——已被外部关闭（终态）或删除
    # 的 action 直接零续写退出，不得用旧对象复活终态（含屏障语义）。
    # 读异常同样退出（零写入=不判死也不复活，重启意图由模型重发；与
    # desired 读异常不判死的不对称是有意的：action 侧写即有复活风险）。
    current, readable = _read_action_quietly(store, action.action_id)
    if not readable or current is None or current.status in _TERMINAL_ACTION_STATUSES:
        return False
    action = current
    _mark_action(store, action, status=status)
    deadline = time.monotonic() + timeout_s
    while True:
        # B：等待零副作用，desired 前进/记录缺失即可废弃（判据与 Phase3
        # 复检一致，屏障占用从最长 ~1800s 收敛到 ≤ 一个 poll 间隔）；
        # 读异常不判死。supersede 后 return，本 worker 零续写。
        supersede_reason = _waiting_supersede_reason(store, action)
        if supersede_reason is not None:
            _supersede_waiting_action(store, action.action_id, supersede_reason)
            return False
        state, probe_detail = _interpret_idle_probe(busy_probe())
        if state != "confirmed_busy":
            if state == "unconfirmable":
                current, readable = _read_action_quietly(store, action.action_id)
                if not readable:
                    # 读异常：跳过记录性写入，仅按非忙碌推进
                    return True
                if current is None or current.status in _TERMINAL_ACTION_STATUSES:
                    return False
                action = current
                # L22: "无法确认"≠"忙碌"——不阻塞推进，但如实记录事实供模型复核。
                _mark_action(
                    store,
                    action,
                    status=status,
                    detail=(
                        f"{probe_detail}；无法确认空闲，按'非忙碌'推进"
                        "（模型可经 status 复核并反对）"
                    ),
                )
            return True
        current, readable = _read_action_quietly(store, action.action_id)
        if readable:
            if current is None or current.status in _TERMINAL_ACTION_STATUSES:
                # 已被 reaper/接管方关闭或删除：等待就此终止，不复活终态。
                return False
            action = current
            overrides = _load_overrides(action.model_override)
        else:
            # 读异常≠缺失：本轮不判死也不续写，继续轮询。
            overrides = []
        match = next((item for item in overrides if item.get("gate") == gate), None)
        if match is not None:
            remaining = [item for item in overrides if item.get("gate") != gate]
            _mark_action(
                store,
                action,
                status=status,
                model_override=(
                    json.dumps(remaining, ensure_ascii=False, sort_keys=True) if remaining else ""
                ),
                detail=(
                    f"model override accepted for {gate} "
                    f"(level={match.get('evidence_level', '')}); advancing waiting phase"
                ),
            )
            return True
        if time.monotonic() >= deadline:
            # EVO-20261106-fbcfb3e6: requester 退场超时 → 结构化 suggested_next，
            # 免去人工推断"run 结束后重发 restart(expected_generation=desired 代)"。
            timeout_next: str | None = None
            if gate == "waiting_for_requester_exit":
                timeout_next = json.dumps(
                    {
                        "kind": "requester_exit_timeout",
                        "suggestion": "requester run 结束后重发 restart",
                        "action": "restart",
                        "params": {"expected_generation": action.deployment_generation},
                    },
                    ensure_ascii=False,
                )
            _mark_action(
                store,
                action,
                status="failed",
                detail=(
                    f"{timeout_detail} after {timeout_s:.0f}s: {probe_detail}; "
                    f"可用 service_control(action=override, action_id={action.action_id}, "
                    f"gate={gate or '<gate>'}, evidence_level=E1|E2|E3, evidence=..., "
                    "reason=...) 附证据推进"
                ),
                next_step=timeout_next,
            )
            return False
        time.sleep(poll_s)


def _parse_iso(value: Any) -> datetime | None:
    """Parse an ISO timestamp as aware UTC; None on missing/unparsable input."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


# started_at 宽限：真实服务 manifest 的 started_at 常为秒级精度（向下截断），
# 与 worker 捕获的微秒级重启发起时刻比较需容忍截断误差，否则新进程会被
# 误判 started_before_restart。
_STARTED_AT_GRACE_S = 2.0


def _read_runtime_manifest(
    store: ManagedServiceDeploymentStore, service: str
) -> dict[str, Any] | None:
    """Best-effort read of a service's startup runtime manifest (None if absent)."""
    path = store.runtime_dir / f"runtime_manifest.{service}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


# 并发重启接管窗口：restart all 与单目标 restart 抢同一台服务时，后者先赢，
# 前者核验只能看到"进程早于我这轮重启发起"→ 判 started_before_restart 而整单
# failed（2026-11-01 实证 svc-798d10eb08c6 vs svc-5964）。只认窗口内、同代的
# succeeded restart 作为接管证据；窗口外的旧成功不计入。
_CONCURRENT_RESTART_WINDOW_S = 900.0


def _concurrent_restart_covers(
    store: ManagedServiceDeploymentStore,
    services: list[str],
    began: datetime | None,
    deployment: Any,
    exclude_action_id: str = "",
) -> dict[str, str]:
    """并发重启接管证据：窗口内、同代的 succeeded restart 动作（按服务映射）.

    只用于消解"我的重启没生效、但该服务已被另一路重启到目标代"这一种假失败；
    进程已死/head 不符/判据缺失都不受此影响。证据面 fail-open：读不到就不接管。
    """
    if began is None or not services:
        return {}
    floor = began.timestamp() - _CONCURRENT_RESTART_WINDOW_S
    try:
        actions = read_all_actions(store)
    except Exception:  # noqa: BLE001 — 读失败不改判失败证据
        return {}
    best: dict[str, tuple[str, str]] = {}
    for action in actions:
        if action.action != "restart" or action.status != "succeeded":
            continue
        if exclude_action_id and action.action_id == exclude_action_id:
            continue
        if deployment is not None and action.deployment_generation != deployment.generation:
            continue
        ts = _parse_iso(action.updated_at)
        if ts is None or ts.timestamp() < floor:
            continue
        # 独立审查 P2-2：与 `_covering_success_action` 同一口径取**最早落定**
        # 的那一个（按 (updated_at, action_id) 最小），不用遍历顺序的
        # setdefault —— 否则 adopted_by 指向的动作会随读到动作的顺序漂移。
        key = (action.updated_at, action.action_id)
        for service in services:
            if action.target not in {service, "all"}:
                continue
            current = best.get(service)
            if current is None or key < current:
                best[service] = key
    return {service: key[1] for service, key in best.items()}


def _bridge_heartbeat_health_problems(
    runtime_root: Path, service: str, pid: int
) -> list[str]:
    """桥服务健康判据：心跳 pid 与 manifest pid 一致、state 属于就绪态。

    与 restart_mirror.sh 的 _start_feishu/_start_wecom 判据同源；ts 若存在
    且明显陈旧（> _BRIDGE_HEARTBEAT_STALE_S）视为不健康。缺失/损坏均明确
    记为健康判据缺失，不冒充通过。
    """
    path = runtime_root / "data" / f"{service}_heartbeat.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ["heartbeat_missing"]
    except (OSError, ValueError, json.JSONDecodeError):
        return ["heartbeat_unreadable"]
    if not isinstance(raw, dict):
        return ["heartbeat_unreadable"]
    problems: list[str] = []
    try:
        raw_pid = raw.get("pid")
        hb_pid = int(raw_pid) if raw_pid is not None else None
    except (TypeError, ValueError, OverflowError):
        hb_pid = None
    if hb_pid is None:
        problems.append("heartbeat_pid_missing")
    elif hb_pid != pid:
        problems.append("heartbeat_pid_mismatch")
    state = str(raw.get("state") or "")
    allowed = {"connected"} if service == "feishu" else {"connected", "authenticated"}
    if state not in allowed:
        problems.append(f"heartbeat_state:{state or 'missing'}")
    ts = raw.get("ts")
    if (
        isinstance(ts, (int, float))
        and not isinstance(ts, bool)
        and math.isfinite(float(ts))
        and float(ts) > 0
        and time.time() - float(ts) > _BRIDGE_HEARTBEAT_STALE_S
    ):
        problems.append("heartbeat_stale")
    return problems


def _web_http_endpoint(runtime_root: Path) -> tuple[str, int] | None:
    """从 runtime_root 的 runtime.toml/.env 只读解析 web 端点（不改进程 env）."""
    env_path = runtime_root / ".env"
    toml_path = runtime_root / "runtime.toml"
    values: dict[str, str] = {}
    try:
        from llm_loop.runtime.resolver import parse_env_file, parse_runtime_toml

        if env_path.is_file():
            values.update(parse_env_file(env_path))
        if toml_path.is_file():
            values.update(parse_runtime_toml(toml_path, service="web"))
    except Exception:  # noqa: BLE001 — 配置不可解析时视为端点判据缺失
        return None
    raw_port = str(values.get("WEB_PORT") or "").strip()
    if not raw_port:
        return None
    try:
        port = int(raw_port)
    except ValueError:
        return None
    if not (1 <= port <= 65535):
        return None
    host = str(values.get("WEB_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    if host in {"0.0.0.0", "::", "[::]"}:
        host = "127.0.0.1"
    return host, port


def _web_http_health_problems(runtime_root: Path) -> list[str]:
    """web 就绪/健康判据：/auth/status 200 且 /ui/v2/ 可路由（2xx/3xx）."""
    endpoint = _web_http_endpoint(runtime_root)
    if endpoint is None:
        return []
    host, port = endpoint
    import urllib.error
    import urllib.request

    base = f"http://{host}:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    problems: list[str] = []
    for label, path, ok_codes in (
        ("auth_status", "/auth/status", range(200, 300)),
        ("ui_v2", "/ui/v2/", range(200, 400)),
    ):
        request = urllib.request.Request(base + path, method="GET")
        try:
            with opener.open(request, timeout=_HEALTH_HTTP_TIMEOUT_S) as response:
                code = int(getattr(response, "status", 0) or 0)
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
        except Exception:  # noqa: BLE001 — 连接失败=健康判据明确不通过
            problems.append(f"http_{label}_unreachable")
            continue
        if code not in ok_codes:
            problems.append(f"http_{label}_{code}")
    return problems


def _service_readiness_problems(
    store: ManagedServiceDeploymentStore,
    service: str,
    manifest: Mapping[str, Any],
    pid: int,
) -> list[str]:
    """服务健康判据：manifest 身份自洽 + 桥心跳 + web HTTP（可用时）."""
    problems: list[str] = []
    recorded_service = str(manifest.get("service") or "")
    if recorded_service and recorded_service != service:
        problems.append(f"manifest_service_mismatch:{recorded_service}")
    if manifest.get("identity_ok") is False:
        problems.append("identity_ok_false")
    runtime_root = store.data_dir.parent
    if service == "web":
        problems.extend(_web_http_health_problems(runtime_root))
    elif service in {"feishu", "wecom"}:
        problems.extend(_bridge_heartbeat_health_problems(runtime_root, service, pid))
    return problems


def _verify_restart_targets(
    store: ManagedServiceDeploymentStore,
    deployment: Any,
    services: list[str],
    restarted_at: str,
    exclude_action_id: str = "",
    *,
    wait: bool = True,
    require_health: bool = False,
) -> tuple[str, str, tuple[str, ...]]:
    """L6/L7: restart 后的**纯证据采集**（三态），不判终态、不自动重跑.

    判据与 compose_service_identity_view 同源：manifest 存在、pid 存活、
    git_head 等于 desired、started_at 不早于本次重启发起时刻（解析失败
    不作判据）。返回 ``(verdict, summary, healthy)``：

    - ``confirmed_ok``: 全部目标机械判据通过；
    - ``confirmed_fail``: 至少一个目标有明确失败证据（pid 死/head 不符/早于重启）；
    - ``criterion_absent``: 无明确失败但判据缺失/未确认（manifest 未现）——
      **判据缺失 ≠ 失败**，不得据此否决（spec 5.4.3-1）。

    ``wait=False`` 供延迟核验单次采样（不阻塞 bounded tick）；``require_health``
    追加服务健康判据（桥心跳 state/pid、web HTTP、manifest service/identity 自洽），
    用于 starting → succeeded 自动对账。healthy 为本次明确判 [ok] 的服务集，
    供按服务粒度屏障释放使用；``_STARTED_AT_GRACE_S`` / ``_VERIFY_MANIFEST_WAIT_S`` /
    ``no_manifest_skip`` 均是**如实披露的证据参数**，不单独作为否决依据。
    """
    services = list(services)
    began = _parse_iso(restarted_at)
    deadline = time.monotonic() + _VERIFY_TIMEOUT_S
    manifest_wait_deadline = time.monotonic() + _VERIFY_MANIFEST_WAIT_S
    seen: set[str] = set()
    skipped: set[str] = set()
    covers = _concurrent_restart_covers(
        store, services, began, deployment, exclude_action_id
    )
    adopted: dict[str, str] = {}
    while True:
        parts: list[str] = []
        failed = False
        healthy: set[str] = set()
        now = time.monotonic()
        for service in services:
            if service in skipped:
                continue
            raw = _read_runtime_manifest(store, service)
            if raw is not None:
                seen.add(service)
            elif service not in seen and now >= manifest_wait_deadline:
                skipped.add(service)
                continue
            if raw is None:
                # 判据暂缺：未确认，不判失败（区别于明确的 unhealthy 证据）
                parts.append(f"{service}[manifest_missing]")
                continue
            try:
                pid = int(raw.get("pid") or 0)
            except (TypeError, ValueError):
                pid = 0
            head = str(raw.get("git_head") or "")
            problems: list[str] = []
            if not _pid_alive(pid):
                problems.append(f"pid_dead:{pid or 0}")
            if deployment is not None and _deployment_kind(deployment) == _ARTIFACT_KIND_WHEEL:
                problems.extend(manifest_identity_problems(raw, deployment))
            else:
                if not head:
                    problems.append("git_head_missing")
                elif deployment is not None and head != deployment.git_head:
                    problems.append("git_head_mismatch")
            started = _parse_iso(raw.get("started_at"))
            if (
                started is not None
                and began is not None
                and started < began - timedelta(seconds=_STARTED_AT_GRACE_S)
            ):
                problems.append("started_before_restart")
            if problems == ["started_before_restart"] and service in covers:
                # 假失败消解：进程由窗口内同代的并发 restart 拉起 → 记明接管来源
                problems = []
                adopted[service] = covers[service]
            audit = raw.get("audit_write_health")
            if isinstance(audit, dict) and audit.get("ok") is False:
                problems.append(f"audit_write_unavailable:{audit.get('stage')}:{audit.get('errno')}")
            if require_health:
                problems.extend(_service_readiness_problems(store, service, raw, pid))
            if problems:
                failed = True
                parts.append(f"{service}[" + ",".join(problems) + "]")
            else:
                note = f" adopted_by={adopted[service]}" if service in adopted else ""
                health_note = " health=ok" if require_health else ""
                parts.append(
                    f"{service}[ok pid={pid} head={head[:12]}{note}{health_note}]"
                )
                healthy.add(service)
        if skipped:
            parts.extend(f"{service}[no_manifest_skip]" for service in sorted(skipped))
        pending = [s for s in services if s not in skipped and s not in healthy]
        if failed:
            verdict = "confirmed_fail"
        elif not pending:
            verdict = "confirmed_ok" if healthy else "criterion_absent"
        else:
            verdict = "criterion_absent"
        summary = f"verify={verdict} " + " ".join(parts)
        if failed or not pending or not wait or now >= deadline:
            return verdict, summary, tuple(sorted(healthy))
        time.sleep(_VERIFY_POLL_S)


def _pid_dead(pid: int) -> bool:
    """Signal 0 plus positive zombie evidence; unknown remains alive."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    # A detached child may be a zombie while its release coordinator is
    # waiting for the terminal receipt. Signal 0 alone reports it as alive.
    try:
        result = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "stat="],
            capture_output=True, text=True, timeout=1.3, check=True,
        )
        states = result.stdout.split()
        return len(states) == 1 and states[0].startswith("Z")
    except (OSError, subprocess.SubprocessError):
        return False


def _find_known_good_release(
    runtime_root: str | Path, *, exclude_git_head: str, target: str | None = None
) -> tuple[str, Path] | None:
    """EVO-20261009-9d116efa G2: receipt 历史最近一条 known-good release。

    扫描 ``data/restart-receipt.log``（倒序），取第一条 ``rc == 0`` 且
    ``authority == "service_control"`` 的 ``git_head_full``（排除当前失败代自身），
    并要求 ``.releases/<full-sha>`` 产物仍在（含 restart 脚本）。无则返回 None——
    不回滚、不猜测。
    """
    log_path = Path(runtime_root) / "data" / "restart-receipt.log"
    if not log_path.is_file():
        return None
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if rec.get("rc") != 0 or rec.get("authority") != "service_control":
            continue
        if target is not None and rec.get("action") not in {target, "all"}:
            continue
        sha = str(rec.get("git_head_full") or "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha) or sha == exclude_git_head:
            continue
        release_dir = Path(runtime_root) / ".releases" / sha
        if not (release_dir / "scripts" / "restart_mirror.sh").is_file():
            continue
        return sha, release_dir
    return None


def _publish_rollback_desired(
    store: ManagedServiceDeploymentStore, failing: ManagedServiceDeployment,
    *, target: str | None = None,
) -> tuple[bool, str, Any]:
    """G2 单次回滚发布：把 desired 切回 receipt 历史最近 known-good release。

    复用 ``build_deployment`` 对既有 ``.releases/<sha>`` 的复用路径（幂等物化 +
    webui 产物 hash 重绑），经 ``compare_and_swap`` 前进一代（期望代 CAS；并发
    re-publish 冲突即放弃回滚，尊重新的接管者）。返回 ``(ok, note, rolled)``。
    """
    found = _find_known_good_release(
        failing.runtime_root, exclude_git_head=failing.git_head, target=target
    )
    if found is None:
        return False, "receipt 历史无可用 known-good（或 .releases 产物缺失）", None
    kg_sha, kg_dir = found
    try:
        rolled = build_deployment(
            code_root=kg_dir,
            runtime_root=failing.runtime_root,
            generation=failing.generation + 1,
        )
        store.compare_and_swap(rolled, expected_generation=failing.generation)
    except DeploymentGenerationConflictError:
        return False, "回滚发布期间期望代已被并发推进，放弃回滚（尊重接管者）", None
    except Exception as exc:  # noqa: BLE001 - 回滚面失败必须显式记录而非冒泡
        return False, f"known-good 重新发布失败: {exc}", None
    note = f"known-good={kg_sha[:9]} → generation={rolled.generation}"
    return True, note, rolled


def _recover_failed_restart(
    store: ManagedServiceDeploymentStore, action: ServiceControlAction,
    failing: ManagedServiceDeployment, rc: int,
) -> None:
    """One scoped recovery action; preserve the original failed deployment identity.

    Existing CAS, barrier adoption and full worker verification govern recovery.
    The recovery origin prevents another rollback if that attempt fails. A script
    exit code alone never proves restoration or releases its admission barrier.
    """
    roll_ok, note, rolled = _publish_rollback_desired(store, failing, target=action.target)
    recovery_id = ""
    if roll_ok and rolled is not None:
        try:
            recovery = store.accept_restart(
                target=action.target, expected_generation=rolled.generation,
                requester_session_id=action.requester_session_id,
                origin=f"auto-rollback:{action.action_id}",
            )
            recovery_id = recovery.action_id
            run_action_worker(store, recovery_id)
            final = store.read_action(recovery_id)
            state = final.status if final is not None else "unknown"
            note += f"; recovery_action={recovery_id} status={state}"
        except (OSError, ValueError, RuntimeError) as exc:
            note += f"; recovery_action={recovery_id or 'not_accepted'} error={exc}"
    original = store.read_action(action.action_id)
    if original is not None:
        _mark_action(
            store, original, status="failed",
            detail=f"{original.detail}; original_rc={rc}; AUTO-ROLLBACK {note}",
            release_barriers="keep",
        )


def _task_service_worker_fence(
    store: ManagedServiceDeploymentStore,
    action: ServiceControlAction,
    deployment: ManagedServiceDeployment,
) -> str | None:
    """Ask the detached Host tools-plane verifier to revalidate the Lease.

    This fixed subprocess boundary keeps runtime kernel imports one-way; it
    reads the durable action itself and never trusts a serialized allow flag.
    """
    if not action.task_lease_id:
        return None
    if action.origin != "task-restart" or action.target == "all":
        return "task_service_action_binding_invalid"
    try:
        worker_script = Path(deployment.code_root) / "src" / "llm_loop" / "tools" / "task_service_worker.py"
        if not worker_script.is_file():
            return "task_service_worker_fence_unavailable:script_missing"
        # Never forward the Web/controller's ambient environment (including
        # provider credentials) into the Host Lease verifier. Build the same
        # deterministic lifecycle environment as other control children, then
        # remove even its trusted PYTHONPATH: this worker bootstraps the exact
        # immutable release source itself, and -I ignores external Python paths.
        clean_env = _control_subprocess_env(
            code_root=deployment.code_root,
            runtime_root=deployment.runtime_root,
        )
        clean_env.pop("PYTHONPATH", None)
        # -I ignores untrusted PYTHONPATH/user-site and cwd while preserving
        # the trusted interpreter's installed cryptography dependencies.
        # -S would also remove the venv site-packages and break signed Lease
        # verification in the real detached process (fail-closed, but unusable).
        proc = subprocess.run(
            [
                sys.executable, "-I", str(worker_script),
                "--data-dir", str(store.data_dir), "--action-id", action.action_id,
            ],
            cwd=deployment.runtime_root,
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001 - no subprocess failure is an allow
        return f"task_service_worker_fence_unavailable:{type(exc).__name__}"
    try:
        result = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return "task_service_worker_fence_invalid_receipt"
    if (
        proc.returncode != 0
        or not isinstance(result, dict)
        or result.get("decision") != "PASS"
        or result.get("action_id") != action.action_id
        or result.get("target") != action.target
        or result.get("generation") != deployment.generation
    ):
        reason = str(result.get("reason") or "task_service_worker_fence_denied") if isinstance(result, dict) else "task_service_worker_fence_denied"
        return reason if re.fullmatch(r"[a-z0-9_:-]{1,120}", reason) else "task_service_worker_fence_denied"
    return None


def _preflight_physical_worker(
    store: ManagedServiceDeploymentStore,
    action: ServiceControlAction,
    deployment: ManagedServiceDeployment,
) -> bool:
    """Check Host authority and inherited audit permissions before cutover."""
    from llm_loop.runtime.audit_health import audit_failure_detail, probe_audit_write

    # A Task Lease is not a detached-worker capability. Re-resolve after
    # idle/CAS/binding, while holding the physical lifecycle lease.
    task_denial = _task_service_worker_fence(store, action, deployment)
    if task_denial is not None:
        _mark_action(
            store, action, status="failed",
            detail=f"task_service_worker_fence_denied: {task_denial}",
            release_barriers=_barrier_services_for_target(action.target),
        )
        return False
    # A detached session does not clear inherited OS sandbox restrictions.
    audit = probe_audit_write(store.data_dir / "audit")
    if not audit["ok"]:
        _mark_action(
            store, action, status="failed", detail=audit_failure_detail(audit),
            stage_fact="not_started",
            release_barriers=_barrier_services_for_target(action.target),
        )
        return False
    return True


def run_action_worker(store: ManagedServiceDeploymentStore, action_id: str) -> int:
    # 生命周期加固（GOAL-20261008-f143e051）：本进程即执行 worker，进入任何
    # 检查/等待前先盖章 pid——deployment 缺失即时退出的孤儿场景同样受益
    # （reaper 可按死 pid 秒级回收）。盖章失败不阻断执行（旧 store 兼容）。
    with contextlib.suppress(OSError, ValueError):
        store.record_worker_pid(action_id, os.getpid())
    action = store.read_action(action_id)
    deployment = store.read()
    if action is None or deployment is None:
        return 2
    # Fail fast on stale binding before entering any waiting phase.
    try:
        build_restart_plan(action, deployment)
    except (ValueError, DeploymentGenerationConflictError) as exc:
        _mark_action(store, action, status="failed", detail=str(exc))
        return 3

    sessions_dir = store.data_dir / "sessions"
    # Phase 1 - requester exit (web/feishu/all): never kill the dispatching
    # session mid-turn, and never hold the lifecycle lease while waiting for
    # it, so desired-state publication stays unblocked.
    if action.target in {"web", "feishu", "all"} and _requester_run_active(
        sessions_dir, action.requester_session_id
    ) and not _wait_for(
        store,
        action,
        status="waiting_for_requester_exit",
        busy_probe=lambda: _requester_run_active(
            sessions_dir, action.requester_session_id
        ),
        poll_s=_REQUESTER_EXIT_POLL_S,
        timeout_s=_REQUESTER_EXIT_TIMEOUT_S,
        timeout_detail="requester run still active",
        gate="waiting_for_requester_exit",
    ):
        return 1

    # Phase 2 - target idle, same target-scoped semantics as the official
    # restart gates (still without the lifecycle lease).
    if not _wait_for(
        store,
        action,
        status="waiting_for_idle",
        busy_probe=lambda: _target_idle_probe(
            target=action.target, runtime_root=deployment.runtime_root, data_dir=store.data_dir
        ),
        poll_s=_IDLE_POLL_S,
        timeout_s=_IDLE_TIMEOUT_S,
        timeout_detail="target still busy",
        gate="waiting_for_idle",
    ):
        return 1

    # Phase 3 + 4 - 物理重启在 lifecycle lease 内（含发布绑定复检，关闭
    # waiting→execute TOCTOU）；重启后只做纯证据采集，在 lease 外执行（慢启动
    # 不阻塞 desired-state 发布）。程序不据核验自动判终态、不自动重跑：明确
    # 证据（ok/fail）幂等落终态，判据缺失置 verify_evidence_ready 交模型裁决。
    # EVO-20261009-9d116efa G2：返回值追加第 4 元 failure_released——rc!=0 且
    # 回执判定零副作用（预检级 not_started）为 True；rc!=0 且未释放（停机级
    # mid-run 失败）为 False；rc==0 或未执行到脚本为 None。外层据此触发
    # 单次 known-good 自动回滚。
    def _run_physical_restart_once() -> tuple[int, Any, str, bool | None]:
        with store.lifecycle_lease():
            with store.lease():
                latest = store.read_action(action_id)
                desired_now = store._read_unlocked()
            if latest is None or desired_now is None:
                _mark_action(
                    store, action, status="failed", detail="action or desired state missing"
                )
                return 2, None, "", None
            try:
                plan = build_restart_plan(latest, desired_now)
            except (ValueError, DeploymentGenerationConflictError) as exc:
                _mark_action(
                    store,
                    latest,
                    status="failed",
                    detail=f"desired deployment advanced while waiting: {exc}",
                )
                return 3, None, "", None
            # P0-A.1: byte-level reverify of the desired binding inside the
            # lifecycle lease, immediately before the physical restart. The
            # generation CAS above only proves identity/generation agreement;
            # this proves the target tree still matches the published commit
            # and WebUI artifact hash at execution time. Drift => fail closed
            # without executing the (possibly pre-P0-A) restart script.
            # Feishu-only restarts do not consume WebUI artifacts, so the dist
            # tree hash is not a hard gate for them. wecom 桥同理（WS 长连接服务，
            # 不跑 WebUI、不消费 webui/dist 产物）——与 feishu 同待遇跳过 WebUI
            # 字节级核验，否则 wecom 重启会因不存在的 dist 消费事实被误拦。
            binding_facts = _binding_problems_structured(
                desired_now,
                code_root=desired_now.code_root,
                runtime_root=desired_now.runtime_root,
                verify_webui=(latest.target not in {"feishu", "wecom"}),
            )
            if binding_facts:
                binding_problems = [problem.text for problem in binding_facts]
                # svc_deploy N2：拒绝事实（detail）逐字不变；可执行下一步作为
                # 独立结构化字段与 detail 在同一次原子写内落盘（无中间态）。
                _mark_action(
                    store,
                    latest,
                    status="failed",
                    detail="deployment binding failed: " + "; ".join(binding_problems),
                    next_step=encode_next_steps(binding_next_steps(binding_facts)),
                )
                return 4, None, "", None
            if not _preflight_physical_worker(store, latest, desired_now):
                return 7, desired_now, "", True
            running = _mark_action(store, latest, status="running")

            # L3/5.x: 把模型经结构化出口举证推进的一致性门禁注入脚本；物理门
            # 永不出现（record_model_override 已拒穿透 identity/physical 类）。
            extra_env = dict(plan.env)
            override_gates = _override_gates_for_action(latest)
            if override_gates:
                extra_env["LFL_RESTART_OVERRIDE_GATES"] = override_gates
            env = _control_subprocess_env(
                code_root=plan.env["LFL_RESTART_CODE_ROOT"],
                runtime_root=plan.env["LFL_RESTART_RUNTIME_ROOT"],
                extra=extra_env,
            )
            restarted_at = _local_now()
            # Recheck again immediately before the physical subprocess; the
            # Lease may have been revoked during plan/env preparation.
            task_denial = _task_service_worker_fence(store, running, desired_now)
            if task_denial is not None:
                _mark_action(
                    store, running, status="failed",
                    detail=f"task_service_worker_fence_denied: {task_denial}",
                    release_barriers=_barrier_services_for_target(running.target),
                )
                return 7, desired_now, "", True
            # S4a（2026-09-22 15:12 gen66 事故 svc-8011bb79）：物理重启绝不能
            # 继承调用方 stdio 的生命周期。S3 的 inline CLI 把自身管道交给
            # restart_mirror，读端先死时 bash 在写输出瞬间被 SIGPIPE 杀死
            # （rc=-13），回执未写、web 停后未起。输出改为落 per-action
            # durable 日志，rc 恒为脚本自身退出状态。
            restart_log = _restart_log_path(
                plan.env["LFL_RESTART_RUNTIME_ROOT"], action_id
            )
            restart_log.parent.mkdir(parents=True, exist_ok=True)
            with restart_log.open("a", encoding="utf-8") as restart_out:
                restart_out.write(
                    f"\n[{restarted_at}] target={latest.target} argv={shlex.join(plan.argv)}\n"
                )
                restart_out.flush()
                proc = subprocess.run(  # noqa: S603 - desired-state-bound fixed argv, no shell
                    list(plan.argv),
                    cwd=plan.cwd,
                    env=env,
                    check=False,
                    stdin=subprocess.DEVNULL,
                    stdout=restart_out,
                    stderr=subprocess.STDOUT,
                )
            rc = int(proc.returncode or 0)
            if rc == 3:
                # EVO-202614-e838325d（Owner 07:51 P0）：starting 超窗——进程存活、
                # warmup+WS 未完成（实测 >90s 旧窗）。**范围记录**：action 置
                # starting（非 failed），屏障 keep，绝不触发全局回滚/旧版重拉；
                # 由运行期对账（心跳/接管）继续观察。旧 pid 回执不冒充新健康；
                # 真崩溃（rc=1）或超限仍按范围恢复。
                # Owner 2026-12-16 00:45 步骤2「服务粒度恢复」：all 目标下部分
                # 服务 starting 不再拖拽全部屏障——按回执 per-service coverage
                # （身份校验同 _consume_restart_failure_receipt：scope/action_id/
                # 陈旧 ts/rc 一致，不可信即返回空 → keep 全体）把 rc==0 的服务
                # 直接释放准入屏障（starting 态不在 §8.3 终态释放集合内，须
                # 显式释放+审计），rc=3/1 的服务继续 keep 待观察/恢复。
                starting_coverage = _consume_starting_receipt_per_service(
                    plan.env["LFL_RESTART_RUNTIME_ROOT"],
                    target=latest.target,
                    rc=rc,
                    action_id=action_id,
                    action_created_at=running.created_at,
                )
                coverage_note = ""
                released_services: tuple[str, ...] = ()
                if starting_coverage:
                    released_services = tuple(
                        sorted(
                            svc for svc, svc_rc in starting_coverage.items()
                            if svc_rc == 0
                        )
                    )
                    kept_services = tuple(
                        sorted(
                            svc for svc, svc_rc in starting_coverage.items()
                            if svc_rc != 0
                        )
                    )
                    coverage_note = (
                        f"; per-service coverage ready={released_services} "
                        f"starting_or_failed_keep={kept_services}"
                    )
                _mark_action(
                    store,
                    running,
                    status="starting",
                    detail=(
                        f"restart_mirror rc=3 starting_timeout (process alive; "
                        f"warmup+WS over window){coverage_note}; log={restart_log}"
                    ),
                    release_barriers="keep",
                )
                for _svc in released_services:
                    _svc_released = store.barriers.release(
                        _svc, operation_id=action_id
                    )
                    _append_exit_audit(
                        store,
                        {
                            "event": "release_service_ready_during_starting",
                            "service": _svc,
                            "operation_id": action_id,
                            "released": bool(_svc_released),
                        },
                    )
                return rc, desired_now, restarted_at, None
            if rc != 0:
                # 脚本输出尾部（真因透传：脚本早崩不写回执时，stderr 尾行
                # 是唯一线索——2026-09-24 unbound DATA_DIR 被陈旧回执掩埋实证）
                script_tail = _read_log_tail(restart_log, 400)
                # R1 (SPEC-20260922-service-control-restart-fixpack-v1): 先消费
                # durable 回执再定屏障命运——预检链标记证明零物理副作用（脚本严格
                # 串行，_stop_* 均在其后），释放本目标全部屏障；其余（无回执/解析
                # 失败/mid-run 标记/scope、rc 不匹配/陈旧回执）维持 §8.3
                # fail-closed keep，恢复路径仍是操作员覆盖 CLI 或后续操作接管。
                released, receipt_note = _consume_restart_failure_receipt(
                    plan.env["LFL_RESTART_RUNTIME_ROOT"],
                    target=latest.target,
                    rc=rc,
                    action_id=action_id,
                    action_created_at=running.created_at,
                    script_output_tail=script_tail,
                )
                _mark_action(
                    store,
                    running,
                    status="failed",
                    detail=f"restart_mirror rc={rc}; receipt={receipt_note}; log={restart_log}",
                    release_barriers=(
                        _barrier_services_for_target(latest.target)
                        if released
                        else "keep"
                    ),
                )
                # Missing/stale receipts cannot prove a stop: retain the barrier but
                # do not stop a healthy service merely to guess at recovery.
                physical_failure = released if released or receipt_note.startswith("stage_fact=") else None
                return rc, desired_now, restarted_at, physical_failure
            return rc, desired_now, restarted_at, None

    # 自核验目标（EVO-20260920-213965a1 案1）：目标全集传入，"是否受
    # manifest 管辖"由 _verify_restart_targets 的首现窗口判定（不受管辖
    # 的目标记 no_manifest_skip，见其 docstring）。
    verify_targets = _verify_services_for_target(action.target, deployment)

    rc, desired_now, restarted_at, failure_released = _run_physical_restart_once()
    if rc != 0 or desired_now is None:
        # EVO-20261009-9d116efa G2：停旧进程后新进程未就绪（receipt 未释放屏障
        # = 已有物理副作用的中途失败，13:55 task_budget_canary_config 事故类，
        # 当时 41 分钟人工回滚）→ 单次自动回滚到 receipt 历史最近一条 known-good
        # generation。仅尝试一次、失败不循环；无 known-good 或 CAS 冲突即放弃，
        # 维持 fail-closed keep 交操作员接管。
        # EVO-202614-e838325d：rc==3（starting 超窗，进程存活）已在上方按范围
        # 记录并直接返回——绝不进入全局回滚（Owner 07:51 两次假阴性回滚实证）。
        if (
            rc != 3
            and rc != 0 and desired_now is not None and failure_released is False
            and not action.origin.startswith("auto-rollback:")
        ):
            _recover_failed_restart(store, action, desired_now, rc)
        return rc or 1

    # Phase 4 - 纯证据采集，在 lifecycle lease 外执行（慢启动不阻塞 desired-state
    # 发布）。L6/L7：程序只产证据，不据核验自动判终态、不自动重跑；终态由模型
    # 经 verify_acknowledge 裁决（design 2.1.3.4）。
    verdict, summary, healthy = _verify_restart_targets(
        store, desired_now, verify_targets, restarted_at, action_id
    )

    identity = _restart_identity(desired_now)
    batch_note = _batch_restart_note(action.target)
    final = store.read_action(action_id)
    if final is None:
        return 2
    if verdict == "confirmed_ok":
        # 机械判据全通过 → 程序幂等处终态（无需模型重复见证）。
        _mark_action(
            store,
            final,
            status="succeeded",
            detail=f"restart_mirror rc=0; {identity}; {summary}{batch_note}",
            verify_evidence=summary,
            verify_verdict=verdict,
            auto_verify_receipt=_auto_verify_receipt(
                final, verdict, converged=True, summary=summary
            ),
        )
        return 0
    if verdict == "confirmed_fail":
        if final.auto_verify:
            _emit_auto_verify_failed_event(store, final, summary)
        _mark_action(
            store,
            final,
            status="failed",
            detail=(
                f"restart_mirror rc=0 but verify evidence shows failure; "
                f"{identity}; {summary}（程序不自动重跑，待模型/新动作裁决）"
            ),
            verify_evidence=summary,
            verify_verdict=verdict,
            # §8.3: 按服务粒度恢复准入——明确判 [ok] 的服务释放屏障；未确认的
            # 服务保留屏障，交给模型覆盖出口或后续动作接管。
            release_barriers=healthy,
            auto_verify_receipt=_auto_verify_receipt(
                final, verdict, converged=False, summary=summary
            ),
        )
        return 5
    # criterion_absent: 判据缺失/未确认 ≠ 失败，不得据此否决（spec 5.4.3-1）。
    # 置非终态 verify_evidence_ready 并保留屏障，交模型 verify_acknowledge 裁决
    # 或显式重试；不自动重跑、不自动判终态。
    _mark_action(
        store,
        final,
        status="verify_evidence_ready",
        detail=(
            f"restart_mirror rc=0; {identity}; {summary}"
            "（判据缺失/未确认，非失败；待 verify_acknowledge 裁决）"
        ),
        verify_evidence=summary,
        verify_verdict=verdict,
        release_barriers="keep",
        auto_verify_receipt=_auto_verify_receipt(
            final, verdict, converged=None, summary=summary
        ),
    )
    return 6


def _auto_verify_receipt(
    action: ServiceControlAction, verdict: str, *, converged: bool | None, summary: str
) -> str | None:
    """EVO-20261106-fbcfb3e6: 终态自动复核回执（未请求 auto_verify 时返回 None）."""
    if not action.auto_verify:
        return None
    return json.dumps(
        {
            "verified_at": _local_now(),
            "desired_generation": action.deployment_generation,
            "verdict": verdict,
            "converged": converged,
            "summary": str(summary or "")[:500],
        },
        ensure_ascii=False,
    )


def reconcile_starting_action(
    store: ManagedServiceDeploymentStore,
    action_id: str,
    *,
    operator: str = "auto-reconcile",
) -> dict[str, Any]:
    """对 starting 动作做一次延迟核验；四服务身份/进程/健康全通过即登记 succeeded.

    设计边界：只读采集证据；任一服务未就绪/判据缺失/desired 已前进/worker 仍活
    → 保持 starting（非终态观察），绝不改写为 succeeded/failed。仅在全部机械
    判据 confirmed_ok 时经标准 ``update_action`` 写终态（释放全部目标屏障、发
    terminal 事件），不重复执行任何物理重启步骤。
    """
    action_read = _read_action_quietly(store, action_id)
    if not action_read[1]:
        return {"action_id": action_id, "status": "skipped", "reason": "unreadable"}
    action = action_read[0]
    if action is None:
        return {"action_id": action_id, "status": "skipped", "reason": "missing"}
    if action.action != "restart":
        return {"action_id": action_id, "status": "skipped", "reason": "not_restart"}
    if action.status != "starting":
        return {
            "action_id": action_id,
            "status": "skipped",
            "reason": f"not_starting status={action.status}",
        }
    try:
        deployment = store.read()
    except (OSError, ValueError):
        deployment = None
    if deployment is None:
        return {"action_id": action_id, "status": "skipped", "reason": "desired_missing"}
    if (
        action.deployment_id != deployment.deployment_id
        or action.deployment_generation != deployment.generation
    ):
        return {
            "action_id": action_id,
            "status": "skipped",
            "reason": "desired_advanced_or_mismatch",
        }
    if action.worker_pid > 0 and not _pid_dead(action.worker_pid):
        return {"action_id": action_id, "status": "skipped", "reason": "worker_alive"}
    services = _verify_services_for_target(action.target, deployment)
    # starting 动作的物理重启开始时刻下界 = action.created_at（updated_at 是
    # rc=3 记账时间，晚于服务实际启动时刻，不能作为 started_at 判据基准）。
    verdict, summary, healthy = _verify_restart_targets(
        store,
        deployment,
        services,
        action.created_at,
        action.action_id,
        wait=False,
        require_health=True,
    )
    if verdict != "confirmed_ok" or set(healthy) != set(services):
        return {
            "action_id": action_id,
            "status": "pending",
            "reason": verdict,
            "summary": summary,
            "healthy": list(healthy),
            "services": list(services),
        }
    identity = _restart_identity(deployment)
    detail = (
        f"starting delayed verification confirmed_ok; {identity}; {summary}"
        "（starting 状态延迟核验全部通过：四服务身份/进程/健康已核，"
        "自动补齐真实成功回执；未重复重启）"
    )
    try:
        updated = store.update_action(
            action_id,
            status="succeeded",
            detail=detail,
            verify_evidence=summary,
            verify_verdict="confirmed_ok",
            auto_verify_receipt=_auto_verify_receipt(
                action, "confirmed_ok", converged=True, summary=summary
            ),
            expected_action=action,
        )
    except (DeploymentGenerationConflictError, FileNotFoundError, ValueError, OSError) as exc:
        return {
            "action_id": action_id,
            "status": "skipped",
            "reason": f"update_conflict: {exc}",
        }
    _append_exit_audit(
        store,
        {
            "event": "starting_reconcile_succeeded",
            "action_id": action_id,
            "operator": operator,
            "services": list(services),
            "verify_verdict": "confirmed_ok",
            "reason_ref": updated.reason_ref,
        },
    )
    return {
        "action_id": action_id,
        "status": "succeeded",
        "services": list(services),
        "verify_evidence": summary,
        "detail": updated.detail,
        "reason_ref": updated.reason_ref,
    }


def reconcile_starting_actions(
    store: ManagedServiceDeploymentStore,
) -> list[dict[str, Any]]:
    """自动对账入口：扫描所有 starting 动作并逐条做延迟核验（幂等）."""
    results: list[dict[str, Any]] = []
    try:
        paths = sorted(
            store.actions_dir.glob("*.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return results
    for path in paths:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict) or raw.get("status") != "starting":
            continue
        results.append(
            reconcile_starting_action(store, path.stem, operator="auto-reconcile")
        )
    return results


def _emit_auto_verify_failed_event(
    store: ManagedServiceDeploymentStore, action: ServiceControlAction, summary: str
) -> None:
    """EVO-20261106-fbcfb3e6: 自动复核失败事件（fail-open，不自动重试）."""
    sid = str(action.requester_session_id or "").strip()
    if not sid:
        return
    try:
        from llm_loop.event_log.store import EventStore

        event_store = EventStore(store.data_dir / "event_logs", enabled=True)
        event_store.append(
            sid,
            "service_action_auto_verify_failed",
            {
                "action_id": action.action_id,
                "target": action.target,
                "generation": action.deployment_generation,
                "summary": str(summary or "")[:500],
                "hint": "自动复核未收敛；保留 verify_acknowledge 待确认，不自动重试",
            },
        )
    except Exception:  # noqa: BLE001 — 事件写入失败不得阻断终态转移
        return


def _restart_log_path(runtime_root: str, action_id: str) -> Path:
    """per-action durable 重启日志路径（S4a：物理重启不继承调用方 stdio）。"""
    return (
        Path(runtime_root)
        / "data"
        / "service-control-restart-logs"
        / f"{action_id}.log"
    )


def _read_log_tail(path: Path, limit: int) -> str:
    """尽力读日志尾部；缺失/不可读时返回空串（真因透传的兜底）。"""
    with contextlib.suppress(OSError):
        return path.read_text(encoding="utf-8", errors="replace")[-limit:]
    return ""


def _restart_identity(desired: ManagedServiceDeployment) -> str:
    """回执身份串：desired 快照的 generation 与身份坐标（§3.2）。

    source checkout 两个坐标仍是 generation + git_head（文本逐字不变）；
    wheel_release 输出 key=wheel:version@sha12（无 git_head 可言，不伪造）。
    """
    if desired.artifact_kind == _ARTIFACT_KIND_WHEEL:
        return (
            f"identity generation={desired.generation} "
            f"key={deployment_identity_key(desired)}"
        )
    return f"identity generation={desired.generation} git_head={desired.git_head}"


def _batch_restart_note(target: str) -> str:
    """all 批量契约披露：批量不含 wecom（不踢在服企微长连接）。

    all 成功**不等于** wecom 已更新，写在回执里，省得下一个人从
    ``wecom restart_required=true`` 反推。
    """
    if target != "all":
        return ""
    return (
        "；all 批量=web/feishu/learning，wecom 不在其中（契约），"
        "需更新 wecom 请单独 restart wecom"
    )


def _tree_sha256(root: Path) -> str:
    files = sorted(path for path in root.rglob("*") if path.is_file())
    if not files:
        raise ValueError(f"WebUI artifact tree is empty: {root}")
    h = hashlib.sha256()
    for path in files:
        rel = path.relative_to(root).as_posix().encode("utf-8")
        blob = path.read_bytes()
        h.update(len(rel).to_bytes(8, "big"))
        h.update(rel)
        h.update(len(blob).to_bytes(8, "big"))
        h.update(blob)
    return h.hexdigest()


def _wheel_release_webui_dist(release: Path) -> Path | None:
    """release venv site-packages 内的 WebUI dist 树（pythonX.Y 不写死）。"""
    for candidate in sorted(
        (release / "venv" / "lib").glob("python*/site-packages/llm_loop/_bundled/webui/dist")
    ):
        if candidate.is_dir():
            return candidate
    return None


def _wheel_webui_binding_problems(
    deployment: ManagedServiceDeployment, release: Path
) -> list[BindingProblem]:
    """wheel release 的 WebUI 资产绑定核验段（自 ``_wheel_binding_problems`` 原样抽出）。

    dist 树缺失/不可读 → WEBUI_ARTIFACT_UNAVAILABLE；树摘要与 desired
    webui_artifact_sha256 不等 → WEBUI_ARTIFACT_MISMATCH。
    """
    problems: list[BindingProblem] = []
    dist = _wheel_release_webui_dist(release)
    if dist is None:
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.WEBUI_ARTIFACT_UNAVAILABLE,
                text="webui artifact unavailable: wheel release has no webui dist tree",
                desired="",
                actual="",
            )
        )
        return problems
    try:
        artifact = _tree_sha256(dist)
    except (OSError, ValueError):
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.WEBUI_ARTIFACT_UNAVAILABLE,
                text="webui artifact unavailable: dist tree unreadable or empty",
                desired="",
                actual="",
            )
        )
        return problems
    if artifact != deployment.webui_artifact_sha256:
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.WEBUI_ARTIFACT_MISMATCH,
                text=(
                    f"webui_artifact_mismatch desired="
                    f"{deployment.webui_artifact_sha256[:12]} "
                    f"actual={artifact[:12]}"
                ),
                desired=deployment.webui_artifact_sha256,
                actual=artifact,
            )
        )
    return problems


def _wheel_binding_problems(
    deployment: ManagedServiceDeployment,
    *,
    runtime: Path,
    verify_webui: bool,
) -> list[BindingProblem]:
    """wheel_release 绑定核验（DESIGN-20261107 §3.2/§2.3）。

    判定（与 source 的 git 绑定核验并列、互不混用）：
    1. runtime_root 一致（复用 RUNTIME_ROOT_MISMATCH）。
    2. release 目录存在且路径不自漂移（WHEEL_RELEASE_MISSING）。
    3. ``.LFL-active-version`` 指针 == desired.version（ACTIVE_POINTER_MISMATCH）。
    4. release wheel 实际字节 sha256 == desired.wheel_sha256
       （WHEEL_SHA256_MISMATCH；wheel 文件缺失归 WHEEL_RELEASE_MISSING）。
    5. verify_webui 时 site-packages 内 WebUI dist 树摘要一致
       （WEBUI_ARTIFACT_UNAVAILABLE / WEBUI_ARTIFACT_MISMATCH）。
    """
    problems: list[BindingProblem] = []
    if str(runtime) != deployment.runtime_root:
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.RUNTIME_ROOT_MISMATCH,
                text=f"runtime_root mismatch desired={deployment.runtime_root} actual={runtime}",
                desired=deployment.runtime_root,
                actual=str(runtime),
            )
        )
    release = Path(deployment.release_dir).expanduser()
    release_resolved = release.resolve()
    if (
        str(release_resolved) != str(release)
        or release.is_symlink()
        or not release.is_dir()
    ):
        problems.append(
            BindingProblem(
                kind=WheelBindingProblemKind.WHEEL_RELEASE_MISSING,
                text=f"wheel release directory missing or unsafe: {release.name}",
                desired=str(release),
                actual=str(release_resolved),
            )
        )
        return problems
    active = runtime / ".LFL-active-version"
    try:
        pointer = active.read_text(encoding="ascii").strip()
    except OSError:
        pointer = ""
    if pointer != deployment.version:
        problems.append(
            BindingProblem(
                kind=WheelBindingProblemKind.ACTIVE_POINTER_MISMATCH,
                text=(
                    f"active_pointer_mismatch desired={deployment.version} "
                    f"actual={pointer or 'missing'}"
                ),
                desired=deployment.version,
                actual=pointer or "missing",
            )
        )
    wheel_name = f"llm_first_loop-{deployment.version}-py3-none-any.whl"
    wheel_file = release / wheel_name
    if wheel_file.is_symlink() or not wheel_file.is_file():
        problems.append(
            BindingProblem(
                kind=WheelBindingProblemKind.WHEEL_RELEASE_MISSING,
                text=f"wheel file missing from release: {wheel_name}",
                desired=wheel_name,
                actual="missing",
            )
        )
    else:
        actual_sha = hashlib.sha256(wheel_file.read_bytes()).hexdigest()
        if actual_sha != deployment.wheel_sha256:
            problems.append(
                BindingProblem(
                    kind=WheelBindingProblemKind.WHEEL_SHA256_MISMATCH,
                    text=(
                        f"wheel_sha256_mismatch desired={deployment.wheel_sha256[:12]} "
                        f"actual={actual_sha[:12]}"
                    ),
                    desired=deployment.wheel_sha256,
                    actual=actual_sha,
                )
            )
    if verify_webui:
        problems.extend(_wheel_webui_binding_problems(deployment, release))
    return problems


def _git_head_binding_problems(
    code: Path, deployment: ManagedServiceDeployment
) -> list[BindingProblem]:
    """git HEAD 绑定核验段（自 ``_binding_problems_structured`` 原样抽出）。

    判定与 git 子进程调用（次数/超时）保持不变：HEAD 不可得记
    GIT_HEAD_UNAVAILABLE；可得但不等记 GIT_HEAD_MISMATCH。
    """
    problems: list[BindingProblem] = []
    try:
        head = subprocess.run(
            ["git", "-C", str(code), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.GIT_HEAD_UNAVAILABLE,
                text=f"git_head unavailable: {type(exc).__name__}",
            )
        )
        head = ""
    if head and head != deployment.git_head:
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.GIT_HEAD_MISMATCH,
                text=f"git_head mismatch desired={deployment.git_head} actual={head}",
                desired=deployment.git_head,
                actual=head,
            )
        )
    return problems


def _binding_problems_structured(
    deployment: ManagedServiceDeployment,
    *,
    code_root: str | Path,
    runtime_root: str | Path,
    verify_webui: bool = True,
) -> list[BindingProblem]:
    """svc_deploy I1: 8 类 binding 判定的结构化事实源。

    判定顺序、条件与 git 子进程调用（次数与超时）与既有
    ``verify_deployment_binding`` **完全一致**，只是把"文本 append"提升为
    "（类别 + 原文 + 取值）append"，使下一步提示由结构化类别派生，而不是读
    文本猜语义（对齐 Q5）。
    """
    code = Path(code_root).expanduser().resolve()
    runtime = Path(runtime_root).expanduser().resolve()
    problems: list[BindingProblem] = []
    if deployment.artifact_kind == _ARTIFACT_KIND_WHEEL:
        # DESIGN-20261107 §3.2：wheel_release 绑定核验不跑 git、不读
        # code_root——身份键是 release 完整性（wheel 字节 sha256）、活动指针
        # 与 WebUI 资产树。任一失配即问题，绝不静默通过。
        return _wheel_binding_problems(
            deployment, runtime=runtime, verify_webui=verify_webui
        )
    if str(code) != deployment.code_root:
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.CODE_ROOT_MISMATCH,
                text=f"code_root mismatch desired={deployment.code_root} actual={code}",
                desired=deployment.code_root,
                actual=str(code),
            )
        )
    if str(runtime) != deployment.runtime_root:
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.RUNTIME_ROOT_MISMATCH,
                text=f"runtime_root mismatch desired={deployment.runtime_root} actual={runtime}",
                desired=deployment.runtime_root,
                actual=str(runtime),
            )
        )
    problems.extend(_git_head_binding_problems(code, deployment))
    try:
        dirty = subprocess.run(
            ["git", "-C", str(code), "status", "--porcelain", "--untracked-files=no"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        if dirty:
            problems.append(
                BindingProblem(
                    kind=BindingProblemKind.TRACKED_WORKTREE_DIRTY,
                    text="code_root tracked worktree is dirty",
                )
            )
    except (OSError, subprocess.SubprocessError) as exc:
        problems.append(
            BindingProblem(
                kind=BindingProblemKind.GIT_STATUS_UNAVAILABLE,
                text=f"git_status unavailable: {type(exc).__name__}",
            )
        )
    if verify_webui:
        try:
            artifact = _tree_sha256(code / "webui" / "dist")
        except (OSError, ValueError) as exc:
            problems.append(
                BindingProblem(
                    kind=BindingProblemKind.WEBUI_ARTIFACT_UNAVAILABLE,
                    text=f"webui artifact unavailable: {exc}",
                )
            )
        else:
            if artifact != deployment.webui_artifact_sha256:
                problems.append(
                    BindingProblem(
                        kind=BindingProblemKind.WEBUI_ARTIFACT_MISMATCH,
                        text=(
                            "webui artifact mismatch "
                            f"desired={deployment.webui_artifact_sha256} actual={artifact}"
                        ),
                        desired=deployment.webui_artifact_sha256,
                        actual=artifact,
                    )
                )
        try:
            verify_webui_source_binding(code)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            problems.append(
                BindingProblem(
                    kind=BindingProblemKind.WEBUI_ARTIFACT_MISMATCH,
                    text=f"webui artifact source binding invalid: {exc}",
                )
            )
    return problems


def verify_deployment_binding(
    deployment: ManagedServiceDeployment,
    *,
    code_root: str | Path,
    runtime_root: str | Path,
    verify_webui: bool = True,
) -> list[str]:
    """Return exact desired-vs-physical binding mismatches; empty means qualified.

    签名与返回值（problem 原文列表，逐字）保持不变；事实源改为
    ``_binding_problems_structured`` 的文本投影，既有断言零改动。
    """
    return [
        problem.text
        for problem in _binding_problems_structured(
            deployment,
            code_root=code_root,
            runtime_root=runtime_root,
            verify_webui=verify_webui,
        )
    ]


_RELEASE_SIDECAR_KEYS: tuple[str, ...] = ("EXPERIENCES_DIR", "METHODS_DIR")


def _release_sidecar_content(runtime: Path) -> str:
    lines = (
        f"EXPERIENCES_DIR={runtime / 'experiences'}",
        f"METHODS_DIR={runtime / 'data' / 'methods'}",
    )
    return "\n".join(lines) + "\n"


def _materialize_release_sidecar(target: Path, runtime: Path) -> None:
    """release checkout 的最小非敏感 dual-root sidecar `.env` 自动物化。

    gen196/gen197 两次实证的确定性发布链缺口：`.releases/<sha>` 是 linked
    worktree 且 DATA_DIR 在 code_root 之外，restart_mirror.sh 的
    _knowledge_binding_preflight 在 `env -u EXPERIENCES_DIR -u METHODS_DIR`
    下运行 `--check-binding`，两键的唯一来源是模块相对 load_env_file() 读
    release/.env；而 release checkout 只含 tracked 快照，天生缺这两行 ⇒
    preflight 报 dual_root_store_binding_missing，此前靠人工后补。

    契约：sidecar 是与 release checkout 同级的衍生工件——仅白名单两键、
    指向 canonical runtime root、mode 0600、fsync 落盘；内容与期望不一致
    （缺键/路径漂移/白名单外键）即原子重写。绝不复制 canonical `.env` 的
    其它键或 secrets。仅在 build_deployment（publish 生命周期锁内）调用。
    """
    sidecar = target / ".env"
    wanted = _release_sidecar_content(runtime)
    try:
        if (
            sidecar.read_text(encoding="utf-8") == wanted
            and (sidecar.stat().st_mode & 0o777) == 0o600
        ):
            return
    except OSError:
        pass
    tmp = sidecar.with_name(f".{sidecar.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, wanted.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, sidecar)
    os.chmod(sidecar, 0o600)
    dir_fd = os.open(str(sidecar.parent), os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _materialize_release_checkout(code: Path, runtime: Path, head: str, artifact: str) -> Path:
    """EVO-20261007-9c6eccf3: 物化固定提交 release checkout，解除 code_root 对开发工作树 HEAD 的绑定。

    2026-10-07 17:25/18:28 实证：publish 后开发树 HEAD 前移导致既有期望代 restart
    precheck git_head mismatch 连续失败。此处把发布代码物化为同仓 linked worktree
    （HEAD 永久钉在 publish 时的 commit），webui/dist 为 gitignored 产物，从开发树
    复制后按 tree-sha 验证。

    语义：release checkout 是纯衍生工件（可再生）。已存在且 HEAD 一致 + tracked
    干净 → 复用（幂等）；HEAD 分歧或 tracked 脏 → 在 publish 时点（lifecycle 锁内）
    重建（remove --force 后重新 add），restart/verify 永不自动 mutation。
    """
    releases = runtime / ".releases"
    releases.mkdir(parents=True, exist_ok=True)
    target = releases / head
    if target.is_dir():
        # 复用前必须确认 target 是本仓注册的 worktree：仓库内的 bogus 目录会让
        # `git -C target rev-parse` 向上爬到父仓库 .git 而误判可复用（已测）。
        listed = subprocess.run(
            ["git", "-C", str(code), "worktree", "list", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout
        registered = f"worktree {target}" in listed
        current = subprocess.run(
            ["git", "-C", str(target), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(target), "status", "--porcelain", "--untracked-files=no"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        if registered and current == head and not dirty:
            _materialize_release_sidecar(target, runtime)
            return target
        # 衍生工件分歧：重建（bogus 非 worktree 目录走 rmtree 兜底）。
        remove = subprocess.run(
            ["git", "-C", str(code), "worktree", "remove", "--force", str(target)],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if remove.returncode != 0 and target.is_dir():
            shutil.rmtree(target)
    subprocess.run(
        ["git", "-C", str(code), "worktree", "prune"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    subprocess.run(
        ["git", "-C", str(code), "worktree", "add", "--detach", str(target), head],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    dist_src = code / "webui" / "dist"
    dist_dst = target / "webui" / "dist"
    if dist_src.is_dir():
        shutil.copytree(dist_src, dist_dst, dirs_exist_ok=True)
    actual = _tree_sha256(dist_dst)
    if actual != artifact:
        raise DeploymentBindingError(
            f"release checkout webui artifact mismatch: expected={artifact} actual={actual}",
            kind=BindingProblemKind.WEBUI_ARTIFACT_MISMATCH,
        )
    _materialize_release_sidecar(target, runtime)
    return target


def build_deployment(
    *,
    code_root: str | Path,
    runtime_root: str | Path,
    generation: int,
) -> ManagedServiceDeployment:
    code = Path(code_root).expanduser().resolve()
    runtime = Path(runtime_root).expanduser().resolve()
    if not code.is_dir() or not runtime.is_dir():
        raise ValueError("code_root/runtime_root must exist")
    head = subprocess.run(
        ["git", "-C", str(code), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "-C", str(code), "status", "--porcelain", "--untracked-files=no"],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    ).stdout.strip()
    if dirty:
        raise DeploymentBindingError(
            "code_root tracked worktree must be clean before publish",
            kind=BindingProblemKind.TRACKED_WORKTREE_DIRTY,
        )
    # An unchanged gitignored dist can belong to an older WebUI source even
    # though its own SHA is internally consistent. Fail before creating any
    # release checkout or changing the desired generation.
    try:
        verify_webui_source_binding(code)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise DeploymentBindingError(
            f"webui artifact source binding failed: {exc}",
            kind=BindingProblemKind.WEBUI_ARTIFACT_MISMATCH,
        ) from exc
    artifact = _tree_sha256(code / "webui" / "dist")
    # EVO-20261007-9c6eccf3: code_root 绑定物化后的 release checkout（固定
    # HEAD），与开发工作树解耦；旧期望代（code_root 仍指开发树）语义不变。
    release = _materialize_release_checkout(code, runtime, head, artifact)
    return ManagedServiceDeployment(
        schema=_DEPLOYMENT_SCHEMA,
        deployment_id=f"deploy-{uuid.uuid4().hex}",
        generation=generation,
        git_head=head,
        code_root=str(release),
        runtime_root=str(runtime),
        webui_artifact_sha256=artifact,
    )


def _default_data_dir(runtime_root: Path) -> Path:
    return runtime_root / "data"


def atomic_write_bytes_file(target: Path, payload: bytes, *, mode: int | None = None) -> None:
    """tmp + fsync + os.replace + 目录 fsync 的通用原子写（durability 归属
    service_control_state surface；供跨模块写盘方复用，避免散落未登记原语）。"""
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        if mode is not None:
            # 审查 P2-3：fd 生命周期内 fchmod（元数据与内容同一 fsync 域），
            # 与既有 pointer 写入器同构，不做 replace 后的路径 chmod。
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, target)
    dir_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def atomic_write_text_file(target: Path, text: str, *, mode: int | None = None) -> None:
    """``atomic_write_bytes_file`` 的 UTF-8 文本便捷封装。"""
    atomic_write_bytes_file(target, text.encode("utf-8"), mode=mode)


def deployment_identity_key(deployment: ManagedServiceDeployment) -> str:
    """统一部署身份键（DESIGN-20261107 §3.2）。

    source checkout（v1/v2）→ 精确 git_head；wheel release →
    ``wheel:<version>@<sha256[:12]>``。两种形态永不碰撞；status/verify/receipt
    的身份比对一律经由本函数，不直接读 ``git_head``（wheel 身份没有它）。
    """
    if deployment.artifact_kind == _ARTIFACT_KIND_WHEEL:
        return f"wheel:{deployment.version}@{deployment.wheel_sha256[:12]}"
    return deployment.git_head


def build_wheel_deployment(
    lfl_home: str | Path,
    *,
    data_dir: str | Path | None = None,
    webui_artifact_sha256: str | None = None,
    generation: int,
    deployment_id: str | None = None,
) -> ManagedServiceDeployment:
    """从 LFL_HOME wheel release 布局读取**真实身份**构建 v2 wheel deployment。

    身份全部来自安装器产物（DESIGN-20261107 §3.2/§2.1）：
    - ``.LFL-active-version`` 指针（唯一版本真值，格式严格校验）；
    - ``releases/LFL-<version>/.installer-wheel.sha256`` 清单（恰好一行、
      文件名即当前 release 的 wheel 名、摘要与实际字节一致）；
    - ``runtime_root = LFL_HOME``、``release_dir``、``data_dir`` 绝对路径。

    指针/清单/字节任一不完整即 ValueError（fail-closed，不猜测、不伪造
    git_head）。不运行 git、不要求源码仓库。
    """
    home = Path(str(lfl_home)).expanduser().resolve()
    if not home.is_dir():
        raise ValueError(f"LFL_HOME does not exist: {home}")
    active = home / ".LFL-active-version"
    if active.is_symlink() or not active.is_file():
        raise ValueError("active-version pointer missing or unsafe")
    version = active.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError(f"active-version pointer is invalid: {version!r}")
    release_dir = home / "releases" / f"LFL-{version}"
    identity = read_release_identity(release_dir)
    if webui_artifact_sha256 is None:
        dist = _wheel_release_webui_dist(release_dir)
        if dist is None:
            raise ValueError("wheel WebUI artifact unavailable")
        webui_artifact_sha256 = _tree_sha256(dist)
    resolved_data = (
        Path(str(data_dir)).expanduser().resolve()
        if data_dir is not None
        else (home / "data").resolve()
    )
    return ManagedServiceDeployment(
        schema=_DEPLOYMENT_SCHEMA_V2,
        artifact_kind=_ARTIFACT_KIND_WHEEL,
        deployment_id=deployment_id or f"deploy-{uuid.uuid4().hex}",
        generation=generation,
        git_head="",
        code_root="",
        runtime_root=str(home),
        data_dir=str(resolved_data),
        webui_artifact_sha256=webui_artifact_sha256,
        version=version,
        wheel_sha256=identity["wheel_sha256"],
        release_dir=identity["release_dir"],
    )


def _missing_webui_artifacts(code_root: str | Path) -> list[str]:
    """svc_deploy I5: 列出会让 build_deployment 产物绑定失败的缺失路径."""
    dist = Path(code_root).expanduser() / "webui" / "dist"
    if not dist.is_dir():
        return [str(dist)]
    if not any(path.is_file() for path in dist.rglob("*")):
        return [str(dist)]
    return []


def _publish_wheel_cli(args: argparse.Namespace) -> int:
    home = Path(args.lfl_home).expanduser().resolve()
    store = ManagedServiceDeploymentStore(args.data_dir or home / "data")
    previous = store.read()
    expected = args.expected_generation
    if expected is None:
        expected = previous.generation if previous else 0
    deployment = build_wheel_deployment(home, data_dir=store.data_dir, generation=expected + 1)
    store.compare_and_swap(deployment, expected_generation=expected)
    print(json.dumps(deployment.to_dict(), ensure_ascii=False, sort_keys=True))
    return 0


def _add_publish_parsers(sub: Any) -> None:
    wheel_publish = sub.add_parser("publish-wheel")
    wheel_publish.add_argument("--lfl-home", required=True)
    wheel_publish.add_argument("--data-dir")
    wheel_publish.add_argument("--expected-generation", type=int, default=None)
    publish = sub.add_parser("publish")
    publish.add_argument(
        "--expected-generation",
        type=int,
        default=None,
        help="期望的当前 desired 代（CAS）；缺省自动取当前代（L14，与工具面一致）",
    )
    publish.add_argument("--code-root", required=True)
    publish.add_argument("--runtime-root", required=True)
    publish.add_argument("--data-dir")



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="llm_loop.runtime.service_control")
    sub = parser.add_subparsers(dest="command", required=True)

    _add_publish_parsers(sub)

    show = sub.add_parser("show")
    show.add_argument("--data-dir", required=True)

    verify = sub.add_parser("verify")
    verify.add_argument("--data-dir", required=True)
    verify.add_argument("--code-root", required=True)
    verify.add_argument("--runtime-root", required=True)
    verify.add_argument("--skip-webui", action="store_true")

    worker = sub.add_parser("worker")
    worker.add_argument("--data-dir", required=True)
    worker.add_argument("--action-id", required=True)

    reconcile = sub.add_parser("reconcile")
    reconcile.add_argument("--data-dir", required=True)
    reconcile.add_argument("--action-id", default="")

    restart_cmd = sub.add_parser("restart")
    restart_cmd.add_argument("--data-dir", required=True)
    restart_cmd.add_argument("--target", choices=_ACTION_TARGETS, default="all")
    restart_cmd.add_argument(
        "--requester",
        default="cli-restart",
        help="requester identity recorded on the durable action (audit)",
    )
    restart_cmd.add_argument(
        "--wait",
        action="store_true",
        help=(
            "inline worker (debug): CLI blocks until terminal state; worst-case "
            f"~{_REQUESTER_EXIT_TIMEOUT_S + _IDLE_TIMEOUT_S}s+ before physical restart. "
            "Default dispatches a detached worker (survives caller timeout/exit)."
        ),
    )

    # svc_deploy I5：CLI 一键部署入口（与工具面 action=update 同名同语义），
    # 附显式别名 deploy。内部只复用既有机械边界，不另起判据。
    update_cmd = sub.add_parser("update", aliases=["deploy"])
    update_cmd.add_argument("--code-root", required=True)
    update_cmd.add_argument("--runtime-root", required=True)
    update_cmd.add_argument("--target", choices=_ACTION_TARGETS, default=None)
    update_cmd.add_argument(
        "--requester",
        default="cli-update",
        help="requester identity recorded on the durable action (audit)",
    )
    update_cmd.add_argument(
        "--reason",
        default="cli-update",
        help="本次更新意图（进审计）；可选、缺省 cli-update（不新增必填门槛）",
    )
    update_cmd.add_argument(
        "--expected-generation",
        type=int,
        default=None,
        help="期望的当前 desired 代（CAS）；缺省自动取当前代",
    )
    update_cmd.add_argument("--data-dir")
    update_cmd.add_argument(
        "--wait",
        action="store_true",
        help=(
            "inline worker (debug): CLI blocks until terminal state; worst-case "
            f"~{_REQUESTER_EXIT_TIMEOUT_S + _IDLE_TIMEOUT_S}s+ before physical restart. "
            "Default dispatches a detached worker (survives caller timeout/exit)."
        ),
    )

    barriers = sub.add_parser("barriers")
    barriers.add_argument("--data-dir", required=True)

    barrier_release = sub.add_parser("barrier-release")
    barrier_release.add_argument("--data-dir", required=True)
    barrier_release.add_argument("--service", required=True)
    barrier_release.add_argument("--operation-id", required=True)
    barrier_release.add_argument(
        "--force",
        action="store_true",
        help="remove a corrupt/unknown-owner barrier (operator cleanup, audited)",
    )
    barrier_release.add_argument("--reason", required=True)

    args = parser.parse_args(argv)
    if args.command == "publish-wheel":
        return _publish_wheel_cli(args)
    if args.command == "publish":
        runtime = Path(args.runtime_root).expanduser().resolve()
        data_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else _default_data_dir(runtime)
        store = ManagedServiceDeploymentStore(data_dir)
        # L14: 模型路径与 CLI 路径语义统一——缺省自动取当前 desired 代，无需先
        # 调 show 记录；并发变化返回当前值供直接重试（AC-11）。
        if args.expected_generation is None:
            current = store.read()
            expected_generation = current.generation if current is not None else 0
        else:
            expected_generation = args.expected_generation
        # svc_deploy I6：publish 失败面自带可执行下一步（脏树/产物缺失结构化，
        # 不再冒泡裸 traceback）；不自动 stash/commit/checkout。
        try:
            deployment = build_deployment(
                code_root=args.code_root,
                runtime_root=runtime,
                generation=expected_generation + 1,
            )
        except ValueError as exc:
            message = str(exc)
            missing = _missing_webui_artifacts(args.code_root)
            if missing or "artifact" in message.lower():
                kind = (
                    BindingProblemKind.WEBUI_ARTIFACT_UNAVAILABLE
                    if missing else BindingProblemKind.WEBUI_ARTIFACT_MISMATCH
                )
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "error": "artifact_missing" if missing else "artifact_stale",
                            "missing": missing,
                            "detail": message,
                            "next_step": _next_steps_view([kind]),
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    file=sys.stderr,
                )
                return 10
            binding_kind = (
                BindingProblemKind.TRACKED_WORKTREE_DIRTY
                if "clean" in message
                else BindingProblemKind.GIT_STATUS_UNAVAILABLE
            )
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": (
                            "dirty_worktree"
                            if binding_kind == BindingProblemKind.TRACKED_WORKTREE_DIRTY
                            else "publish_rejected"
                        ),
                        "detail": message,
                        "next_step": _next_steps_view([binding_kind]),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
            return 10
        try:
            store.compare_and_swap(deployment, expected_generation=expected_generation)
        except DeploymentGenerationConflictError as exc:
            current = store.read()
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "generation_conflict",
                        "current": current.generation if current is not None else 0,
                        "detail": str(exc),
                        "next_step": _next_steps_view([NEXT_STEP_KIND_GENERATION_CONFLICT]),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
            return 9
        # EVO-20260924-dc3c7c78：成功回执附只读收敛快照——发布成功那一眼
        # 就能看到 lagging 服务，替代事后告警发现；读取失败只缺省该键。
        publish_out = deployment.to_dict()
        with contextlib.suppress(OSError, ValueError, json.JSONDecodeError):
            publish_out["convergence"] = compose_convergence_view(store)
        print(json.dumps(publish_out, ensure_ascii=False, sort_keys=True))
        return 0
    if args.command == "show":
        deployment = ManagedServiceDeploymentStore(args.data_dir).read()
        print(json.dumps(deployment.to_dict() if deployment else {}, ensure_ascii=False, sort_keys=True))
        return 0
    if args.command == "verify":
        deployment = ManagedServiceDeploymentStore(args.data_dir).read()
        if deployment is None:
            print("managed service deployment is not published", file=sys.stderr)
            return 4
        binding_facts = _binding_problems_structured(
            deployment,
            code_root=args.code_root,
            runtime_root=args.runtime_root,
            verify_webui=not bool(args.skip_webui),
        )
        if binding_facts:
            problems = [problem.text for problem in binding_facts]
            print(
                json.dumps(
                    {
                        "ok": False,
                        "problems": problems,
                        "next_step": _next_steps_view([problem.kind for problem in binding_facts]),
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 5
        print(json.dumps({"ok": True, "generation": deployment.generation}, ensure_ascii=False))
        return 0
    if args.command == "worker":
        return run_action_worker(ManagedServiceDeploymentStore(args.data_dir), args.action_id)
    if args.command == "reconcile":
        store = ManagedServiceDeploymentStore(args.data_dir)
        if args.action_id:
            results = [
                reconcile_starting_action(store, args.action_id, operator="cli-reconcile")
            ]
        else:
            results = reconcile_starting_actions(store)
        pending = [r for r in results if r.get("status") == "pending"]
        print(
            json.dumps(
                {
                    "ok": not pending,
                    "results": results,
                    "pending": len(pending),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 3 if pending else 0
    if args.command == "restart":
        # S3（简化包 2026-09-22）：一条命令的受控重启——受理 + worker 内联。
        # 直连脚本与动作链并存是事故放大器（直连不写回执 → stable 落后、操作员
        # 需懂两套语义）；此后操作员/模型只走这一扇门，回执必写、屏障全托管，
        # 直连 restart_mirror.sh 退为应急通道。rc 透传 worker（脚本/核验结论）。
        store = ManagedServiceDeploymentStore(args.data_dir)
        deployment = store.read()
        if deployment is None:
            print(
                json.dumps(
                    {"ok": False, "error": "desired deployment not published"},
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 7
        try:
            action = store.accept_restart(
                target=args.target,
                expected_generation=deployment.generation,
                requester_session_id=args.requester,
                origin="restart",
            )
        except (DeploymentGenerationConflictError, BarrierConflictError) as exc:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": str(exc),
                        "next_step": _next_steps_view([NEXT_STEP_KIND_GENERATION_CONFLICT]),
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 8
        print(
            json.dumps(
                {
                    "ok": True,
                    "action_id": action.action_id,
                    "target": args.target,
                    "generation": deployment.generation,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        if args.wait:
            # 调试语义：内联 worker 直到终态。启动前显式提示最坏 wall time，
            # 避免调用方（如 execute_command 默认 30s 超时）误杀内联 worker 后
            # action 卡 waiting、屏障持有至 stale reap（最长 2100s）。
            print(
                "[cli-restart] inline worker (--wait): worst-case "
                f"~{_REQUESTER_EXIT_TIMEOUT_S + _IDLE_TIMEOUT_S}s+ before physical "
                "restart; caller timeout below this will orphan the waiting action",
                file=sys.stderr,
                flush=True,
            )
            rc = run_action_worker(store, action.action_id)
        else:
            # 生命周期加固（GOAL-20261008-f143e051）：默认与工具面同款 detached
            # worker——受理后立即返回，worker 独立于调用方存活，杜绝 caller
            # 超时把 waiting action 留成孤儿屏障。
            spawn_service_control_worker(store, action.action_id)
            rc = 0
        final = store.read_action(action.action_id)
        # svc_deploy I6：末行 JSON 只增键（next_step）、不增行；detail 的既有
        # [:400] 行为与 rc 语义不变。
        receipt: dict[str, Any] = {
            "ok": bool(final is not None and final.status == "succeeded"),
            "action_id": action.action_id,
            "status": final.status if final else "missing",
            # L19: 展示片段 + 稳定 ref，完整原因经 reason_ref 可回读。
            "detail": (final.detail if final else "")[:400],
            "reason_ref": final.reason_ref if final else "",
            "next_step": decode_next_steps(final.next_step if final else ""),
        }
        if not args.wait:
            # detached 回执如实反映瞬时态：非 succeeded 但 ok=False 并非失败，
            # 附 detached 标记与收敛视图说明仍在执行。
            receipt["ok"] = True
            receipt["detached"] = True
            receipt["hint"] = "worker detached; poll status/show for terminal state"
            with contextlib.suppress(OSError, ValueError, json.JSONDecodeError):
                receipt["convergence"] = compose_convergence_view(store)
        print(
            json.dumps(receipt, ensure_ascii=False),
            flush=True,
        )
        return rc
    if args.command in {"update", "deploy"}:
        # svc_deploy I5：单语义「固化期望部署 + 物理生效」。内部依次复用既有
        # build_deployment → compare_and_swap → accept_restart → run_action_worker，
        # 不新增判据、不绕过 CAS/绑定核验/屏障/两阶段等待；执行形态与既有 CLI
        # restart 一致（同步内联 worker）。
        runtime = Path(args.runtime_root).expanduser().resolve()
        data_dir = (
            Path(args.data_dir).expanduser().resolve()
            if args.data_dir
            else _default_data_dir(runtime)
        )
        store = ManagedServiceDeploymentStore(data_dir)
        derivation: RestartTargetDerivation | None = None
        if args.target:
            restart_target = args.target
        else:
            derivation = derive_restart_target(args.code_root)
            if derivation.target is None:
                # T2（2026-10-27）：推导不出不得静默兜底 all——先于
                # build_deployment/compare_and_swap 拒绝，零 publish/CAS 副作用。
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "error": "NEEDS_TARGET",
                            "basename": derivation.basename,
                            "targets": list(_ACTION_TARGETS),
                            "example": (
                                "python -m llm_loop.runtime.service_control update "
                                f"--code-root {args.code_root} "
                                f"--runtime-root {args.runtime_root} --target web"
                            ),
                            "detail": (
                                "code_root basename 无法按 token 精确匹配唯一推导 "
                                "restart_target（需恰好一个服务名 token；无服务名或"
                                "多服务歧义均不推导），请显式指定 --target；"
                                "本次未产生任何 publish/CAS 写入"
                            ),
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    file=sys.stderr,
                )
                return 2
            restart_target = derivation.target
        if args.expected_generation is None:
            current = store.read()
            expected_generation = current.generation if current is not None else 0
        else:
            expected_generation = args.expected_generation
        try:
            deployment = build_deployment(
                code_root=args.code_root,
                runtime_root=runtime,
                generation=expected_generation + 1,
            )
        except ValueError as exc:
            message = str(exc)
            missing = _missing_webui_artifacts(args.code_root)
            if missing or "artifact" in message.lower():
                kind = (
                    BindingProblemKind.WEBUI_ARTIFACT_UNAVAILABLE
                    if missing else BindingProblemKind.WEBUI_ARTIFACT_MISMATCH
                )
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "error": "artifact_missing" if missing else "artifact_stale",
                            "missing": missing,
                            "detail": message,
                            "next_step": _next_steps_view([kind]),
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    file=sys.stderr,
                )
                return 10
            binding_kind = (
                BindingProblemKind.TRACKED_WORKTREE_DIRTY
                if "clean" in message
                else BindingProblemKind.GIT_STATUS_UNAVAILABLE
            )
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": (
                            "dirty_worktree"
                            if binding_kind == BindingProblemKind.TRACKED_WORKTREE_DIRTY
                            else "publish_rejected"
                        ),
                        "detail": message,
                        "next_step": _next_steps_view([binding_kind]),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
            return 10
        try:
            store.compare_and_swap(deployment, expected_generation=expected_generation)
        except DeploymentGenerationConflictError as exc:
            current = store.read()
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "generation_conflict",
                        "current": current.generation if current is not None else 0,
                        "detail": str(exc),
                        "next_step": _next_steps_view([NEXT_STEP_KIND_GENERATION_CONFLICT]),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
            return 9
        except ValueError as exc:
            print(
                json.dumps(
                    {"ok": False, "error": "publish_rejected", "detail": str(exc)},
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
            return 10
        try:
            action = store.accept_restart(
                target=restart_target,
                expected_generation=deployment.generation,
                requester_session_id=args.requester,
                origin="update",
            )
        except (DeploymentGenerationConflictError, BarrierConflictError) as exc:
            # desired 已推进但物理未受理：如实回报已生效的一半（partial）。
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": str(exc),
                        "generation": deployment.generation,
                        "git_head": deployment.git_head,
                        "next_step": _next_steps_view([NEXT_STEP_KIND_GENERATION_CONFLICT]),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
            return 8
        accepted: dict[str, Any] = {
            "ok": True,
            "action_id": action.action_id,
            "target": restart_target,
            "generation": deployment.generation,
            "git_head": deployment.git_head,
            "origin": "update",
        }
        if derivation is not None:
            # T2：目标由推导得来 → 显式标注推导依据；显式 --target 不标注。
            accepted["derived_from"] = {
                "basename": derivation.basename,
                "matched_token": derivation.matched_token,
            }
        print(json.dumps(accepted, ensure_ascii=False), flush=True)
        if args.wait:
            # 调试语义同 restart：内联 worker；显式提示最坏 wall time。
            print(
                "[cli-update] inline worker (--wait): worst-case "
                f"~{_REQUESTER_EXIT_TIMEOUT_S + _IDLE_TIMEOUT_S}s+ before physical "
                "restart; caller timeout below this will orphan the waiting action",
                file=sys.stderr,
                flush=True,
            )
            rc = run_action_worker(store, action.action_id)
        else:
            # 生命周期加固（GOAL-20261008-f143e051）：默认 detached worker，
            # publish/CAS 已生效，物理生效由 detached worker 完成。
            spawn_service_control_worker(store, action.action_id)
            rc = 0
        final = store.read_action(action.action_id)
        # EVO-20260924-dc3c7c78：终局回执附只读收敛快照——重启完成后同一眼
        # 看到仍 lagging 的服务；读取失败只缺省该键。
        update_out: dict[str, Any] = {
            "ok": bool(final is not None and final.status == "succeeded"),
            "action_id": action.action_id,
            "status": final.status if final else "missing",
            "detail": (final.detail if final else "")[:400],
            "reason_ref": final.reason_ref if final else "",
            "next_step": decode_next_steps(final.next_step if final else ""),
        }
        if not args.wait:
            # detached 回执如实反映瞬时态：desired 已固化、worker 正在执行；
            # ok=True 语义 = 受理+发布成功，物理生效看 convergence/status。
            update_out["ok"] = True
            update_out["detached"] = True
            update_out["hint"] = "worker detached; poll status/show for terminal state"
        with contextlib.suppress(OSError, ValueError, json.JSONDecodeError):
            update_out["convergence"] = compose_convergence_view(store)
        print(json.dumps(update_out, ensure_ascii=False), flush=True)
        return rc
    if args.command == "barriers":
        registry = ManagedServiceDeploymentStore(args.data_dir).barriers
        print(
            json.dumps(
                {"barriers": [b.to_view() for b in registry.snapshot()]},
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    if args.command == "barrier-release":
        registry = ManagedServiceDeploymentStore(args.data_dir).barriers
        released = (
            registry.force_release(args.service, reason=args.reason)
            if args.force
            else registry.release(args.service, operation_id=args.operation_id)
        )
        if not released:
            print(
                json.dumps(
                    {
                        "released": False,
                        "service": args.service,
                        "operation_id": args.operation_id,
                        "hint": "owner mismatch or barrier absent; use `barriers` to list owners",
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 6
        logger.warning(
            "service admission barrier released: service=%s operation=%s reason=%s",
            args.service,
            args.operation_id,
            args.reason,
        )
        print(
            json.dumps(
                {"released": True, "service": args.service, "reason": args.reason},
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    return 2


def scan_unacknowledged_failed_actions(data_dir: str | Path) -> list[dict[str, Any]]:
    """EVO-20260924-8266b693 B：扫最近 24h failed 且未确认的 restart 动作（≤10 条）.

    "待确认"语义：failed 且 acknowledged_at 为空。desired 代已前进（被新动作
    接管/supersede）**不再抹除**——痕迹保留（superseded=True 标注）直到
    verify_acknowledge(verdict=accept) 确认，堵"接管即抹痕"。
    供 factory pending_actions 投影与会话开场状态提醒共用；fail-open。
    """
    results: list[dict[str, Any]] = []
    try:
        from datetime import datetime

        store = ManagedServiceDeploymentStore(data_dir)
        desired_generation: int | None = None
        try:
            deployment = store.read()
            desired_generation = deployment.generation if deployment else None
        except Exception:  # noqa: BLE001 — 过滤信息缺失时按未 supersede 处理
            desired_generation = None
        cutoff = system_local_now().timestamp() - 24 * 3600
        actions_all = read_all_actions(store)
        for path in sorted(
            (p for p in store.actions_dir.glob("*.json") if p.is_file()),
            key=lambda p: p.name,
            reverse=True,
        )[:40]:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if raw.get("action") != "restart" or raw.get("status") != "failed":
                continue
            if str(raw.get("acknowledged_at") or "").strip():
                continue  # 已确认 → 不占投影/提醒
            raw_generation = raw.get("deployment_generation")
            superseded = bool(
                desired_generation is not None
                and isinstance(raw_generation, int)
                and raw_generation < desired_generation
            )
            try:
                updated_ts = datetime.fromisoformat(str(raw.get("updated_at"))).timestamp()
            except ValueError:
                updated_ts = 0.0
            if updated_ts < cutoff:
                continue
            cover = _covering_success_action(
                actions_all,
                failed_id=str(raw.get("action_id") or ""),
                target=str(raw.get("target") or ""),
                created_at=str(raw.get("created_at") or ""),
                generation=raw_generation if isinstance(raw_generation, int) else None,
            )
            results.append(
                {
                    "action_id": raw.get("action_id"),
                    "target": raw.get("target"),
                    "generation": raw_generation,
                    "updated_at": raw.get("updated_at"),
                    "detail": str(raw.get("detail") or "")[:160],
                    "superseded": superseded,
                    "covered": cover is not None,
                    "covered_by": cover.action_id if cover is not None else None,
                }
            )
            if len(results) >= 10:
                break
    except Exception:  # noqa: BLE001 — 扫描 fail-open
        return []
    return results


def scan_publish_closeout_pending(data_dir: str | Path) -> list[dict[str, Any]]:
    """EVO-20261112-fd945e83（D8）：扫已验证发布完成、待收口的 update 动作（≤5 条）.

    「发布完成」判定（全机械）：origin=update（publish+restart 单语义链）的
    restart 记录 status=succeeded 且 verify_verdict=confirmed_ok，target 含
    web（web/all）。仅当前 desired 代（旧代发布已被接管，收口义务随代收
    权威转移）；updated_at 24h TTL；显式 dismissed 标记（data/state/
    publish_closeout/<action_id>.json 含 dismissed_at）优先豁免——
    promo_closeout.py 收口成功后写标记，提醒闭合即停。
    供 factory pending_actions 投影与发布完成提醒通知共用；fail-open。
    """
    results: list[dict[str, Any]] = []
    try:
        from datetime import datetime
        from pathlib import Path as _Path

        store = ManagedServiceDeploymentStore(data_dir)
        desired_generation: int | None = None
        try:
            deployment = store.read()
            desired_generation = deployment.generation if deployment else None
        except Exception:  # noqa: BLE001 — desired 缺失时按不过滤旧代处理
            desired_generation = None
        cutoff = system_local_now().timestamp() - 24 * 3600
        dismissed_dir = _Path(data_dir) / "state" / "publish_closeout"
        # 审查修复（R1 P2-5）：按 mtime 倒序（动作文件名不含时间戳，字典序
        # ≠新近度——防 cap 外静默漏项）；action_id 形状校验防意外内容进
        # 提示面（与 dismissal 写侧同一约束）。
        def _mtime(p: Any) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return 0.0

        for path in sorted(
            (p for p in store.actions_dir.glob("*.json") if p.is_file()),
            key=_mtime,
            reverse=True,
        )[:400]:  # 审查修复（R2 P2-5a）：先过滤后截断——上限从 40 提到 400，
            #   且循环内有 len(results)>=5 早停；24h 内 400 个更新动作仍
            #   覆盖不到合格项才会漏（残余已记录，事件流审计不受影响）。
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            action_id = str(raw.get("action_id") or "")
            if not re.fullmatch(r"[A-Za-z0-9._-]+", action_id):
                continue
            if raw.get("action") != "restart" or raw.get("status") != "succeeded":
                continue
            if str(raw.get("origin") or "") != "update":
                continue  # 纯 restart 无新发布产物，不产生收口义务
            if str(raw.get("target") or "") not in ("web", "all"):
                continue
            if str(raw.get("verify_verdict") or "") != "confirmed_ok":
                continue  # 发布成功且健康通过（EVO 判据链）
            raw_generation = raw.get("deployment_generation")
            # 审查修复（R2 P2-5b）：非 int 代数不再绕过旧代过滤——
            # 代不可读（缺字段保持原语义=当作当前代；存在但不可解析）
            # 按旧代处理（fail-closed：宁可漏一次提醒，不把陈旧义务
            # 永久顶在提示面）。记录留在事件流，审计不受影响。
            if desired_generation is not None and not isinstance(raw_generation, int):
                _raw_gen_str = str(raw_generation)
                if _raw_gen_str.strip() and _raw_gen_str != "None":
                    try:
                        raw_generation = int(_raw_gen_str)
                    except ValueError:
                        continue  # 代存在但不可解析 → 按旧代跳过
                else:
                    raw_generation = None
            if (
                desired_generation is not None
                and isinstance(raw_generation, int)
                and raw_generation < desired_generation
            ):
                continue  # 旧代已被接管：收口义务随新代转移，不再提醒
            try:
                updated_ts = datetime.fromisoformat(str(raw.get("updated_at"))).timestamp()
            except ValueError:
                updated_ts = 0.0
            if updated_ts < cutoff:
                continue
            action_id = str(raw.get("action_id") or "")
            if action_id and (dismissed_dir / f"{action_id}.json").is_file():
                continue  # 已收口（promo_closeout 写标记）→ 闭合即停
            results.append(
                {
                    "action_id": action_id,
                    "target": raw.get("target"),
                    "generation": raw_generation,
                    "updated_at": raw.get("updated_at"),
                    "detail": str(raw.get("detail") or "")[:160],
                    "verify_evidence": str(raw.get("verify_evidence") or "")[:200],
                    "deployment_id": raw.get("deployment_id"),
                }
            )
            if len(results) >= 5:
                break
    except Exception:  # noqa: BLE001 — 扫描 fail-open
        return []
    return results


def write_publish_closeout_dismissal(
    data_dir: str | Path, action_id: str, *, by: str, receipt: str = ""
) -> bool:
    """EVO-20261112-fd945e83：写收口豁免标记（promo_closeout/运维调用；幂等）."""
    try:
        from pathlib import Path as _Path

        action_id = str(action_id or "").strip()
        # 审查修复（R2 P2-3）：与 scan 侧同一严格形状——非 [A-Za-z0-9._-]
        # 一律拒绝（原「只拦 / 与 ..」比读取侧松，注释还声称同约束）。
        if not re.fullmatch(r"[A-Za-z0-9._-]+", action_id):
            return False
        d = _Path(data_dir) / "state" / "publish_closeout"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{action_id}.json"
        if p.is_file():
            return True  # 幂等
        p.write_text(
            json.dumps(
                {
                    "schema": "publish-closeout-dismissal/v1",
                    "action_id": action_id,
                    "by": by,
                    "receipt": receipt,
                    "dismissed_at": system_local_now().isoformat(),
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        return True
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    raise SystemExit(main())
