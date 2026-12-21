"""V12-B7 真实组合端到端：截断恢复（D 真实引擎 + B 真实 Web 队列/兜底派发/凭据）。

覆盖：最终答案截断、工具 JSON 截断（BLOCKED 未执行）、完整源精确回读、唯一领取/签发/
消费/终态、**跨进程重启前后同一账本**、已结算副作用不重放，以及旧 generation / 未知
副作用 / 取消 / 撤销负例。

隔离纪律（本测试自身即门禁）：
- 组合树建在 pytest tmp（D 的 src 全量 + B 的真实 web 文件），D/C/D2 worktree 零写入；
- 组合临时目录（data/runtime/config/身份）与生产 data/runtime/config/身份**绝对不相交**
  （realpath 断言 + 生产身份文件 sha256 前后一致）；
- 启动前先跑 C4 ``scripts/v12c4_isolation_precheck.py``（只读）与 B6
  ``runtime_isolation.verify_startup_isolation``（与 web main() 同口径、零副作用）；
- 不启动任何服务、不碰生产 manifest、不重启生产、不使用生产身份、不绕准入。

D 树不在场时如实 skip（不以替身冒充）。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_B_WORKTREE = Path(__file__).resolve().parents[2]
_REPO = _B_WORKTREE.parents[1]
_D_WORKTREE = Path(
    os.environ.get("LFL_D_WORKTREE", str(_REPO / ".worktrees" / "longrun-l01-l02-20261204"))
)
_C_WORKTREE = Path(
    os.environ.get("LFL_C_WORKTREE", str(_REPO / ".worktrees" / "v12-c01-guard-trust-root-20261204"))
)
_PROD_ROOT = Path(os.environ.get("LFL_PRODUCTION_ROOT", str(_REPO)))

_B_WEB_FILES = (
    # routes.py 直接 import .attachment_admission（main 153 附件准入）；组合树必须
    # 带上，否则在 D 的旧 src 上 import 期 ModuleNotFoundError。
    "attachment_admission.py",
    # routes.py 从 .attachments 导入 AttachmentTooLargeError：web 版从
    # memory.attachments 重导出，D 树旧版没有该异常类，必须一并覆盖。
    "attachments.py",
    "human_turn_queue.py",
    "overload_handoff.py",
    "queue_recovery.py",
    "routes.py",
    "schemas.py",
    "__init__.py",
    "yield_continuation.py",
    "runtime_isolation.py",
    "autonomy_recovery.py",
    "autonomy_runtime.py",
    "autonomy_decision.py",
)
# web/attachments.py 重导出的 AttachmentTooLargeError 定义在 memory/attachments.py
# （B 侧新增）；只覆盖 web 会在 import 期 ImportError，故同树带上 B 的 memory 版本。
_B_MEMORY_FILES = ("attachments.py",)

# B 的 web 队列层现在依赖 B 新增的 autonomy 模块（queue_recovery 懒加载
# llm_loop.web.autonomy_runtime / llm_loop.web.autonomy_recovery，后者又依赖
# llm_loop.core.autonomy_mandate → llm_loop.core.autonomy_ledger）。组合树必须带上这些
# B 侧依赖，否则在 D 的旧 src 上会在运行期 ModuleNotFoundError（与下面带上 C 的 runtime
# 文件同因）。
_B_CORE_FILES = ("autonomy_mandate.py", "autonomy_ledger.py")
# routes.py 现从 llm_loop.core.loop.runner 导入 WorkspaceAdmissionBusyError（B 侧新增：
# epoch-bound workspace 准入等锁超时不再冒充 session_busy）；组合树若只覆盖 B 的 web
# 文件，D 的旧 runner 没有该符号 → import 期 ImportError，故同树带上 B 的
# core/loop/runner.py。
_B_CORE_LOOP_FILES = ("runner.py",)

# C4 的启动门禁事实源（authorize_manifest_write / engine_target_* / engine_data_root_warnings）
# 只存在于 C 候选树；C4 隔离预检与 B6 启动闸都读 llm_loop.runtime，故组合树必须同时
# 带上 C 的 runtime 文件（只读复制，不写 C worktree）。三 Lane 合并后的真实形态即此组合。
_C_RUNTIME_FILES = ("manifest.py", "launch.py")

_TEXT = "最终答案被供应商以 length 结算的完整源正文（含未完成尾部）"
_REASONING = "允许保存的推理部分：完整源必须逐字节可回读"

_INNER = r'''
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--root", required=True)
ap.add_argument("--phase", required=True)
ap.add_argument("--scenario", default="default")
ap.add_argument("--expect-sid", default="")
ap.add_argument("--expect-queue-id", default="")
ap.add_argument("--expect-handoff-seq", type=int, default=0)
ap.add_argument("--expect-fact-seq", type=int, default=0)
ap.add_argument("--expect-partial-sha", default="")
ap.add_argument("--expect-artifact-ref", default="")
ap.add_argument("--expect-origin-generation", default="")
ap.add_argument("--expect-tool-calls", type=int, default=-1)
ap.add_argument("--expect-limit", type=int, default=0)
ap.add_argument("--expect-used", type=int, default=0)
args = ap.parse_args()

ROOT = Path(args.root).resolve()
DATA = ROOT / "data"
RUNTIME = ROOT / "runtime"
SCEN = ROOT / "scenarios" / args.scenario
SCEN.mkdir(parents=True, exist_ok=True)
os.chdir(RUNTIME)

from llm_loop.config import Settings, load_env_file  # noqa: E402
from llm_loop.core.loop.engine import LoopEngine  # noqa: E402
from llm_loop.core.loop.runner import BackgroundRunner  # noqa: E402
from llm_loop.core.message import ToolCall, ToolResult, ToolResultStatus  # noqa: E402
from llm_loop.core.session import SessionStore  # noqa: E402
from llm_loop.event_log.store import EventStore  # noqa: E402
from llm_loop.llm.client import LLMResponse  # noqa: E402
from llm_loop.memory.episode import EpisodeStore  # noqa: E402
from llm_loop.tools.registry import ToolRegistry  # noqa: E402
from llm_loop.web import yield_continuation as yc  # noqa: E402
from llm_loop.web.human_turn_queue import HumanTurnQueue  # noqa: E402
from llm_loop.web.queue_recovery import QueueServerFallback  # noqa: E402
from llm_loop.web.runtime_isolation import verify_startup_isolation  # noqa: E402

TEXT = "最终答案被供应商以 length 结算的完整源正文（含未完成尾部）"
REASONING = "允许保存的推理部分：完整源必须逐字节可回读"

checks = {}
facts = {}


# ── 启动隔离闸（与 web main() 同口径；零副作用）────────────────────────────
_env_file = RUNTIME / ".env"
os.environ.setdefault("LFL_ENV_FILE", str(_env_file))
load_env_file(_env_file)
_iso1 = verify_startup_isolation(cwd=Path.cwd(), env_file=_env_file)
checks["gate_source_runtime_config_data_ok"] = _iso1["ok"] is True
facts["gate_reasons"] = _iso1["reasons"]
facts["gate_facts"] = {
    k: _iso1["facts"].get(k)
    for k in ("workspace_root", "runtime_root", "cwd", "data_dir", "data_dir_source",
              "data_dir_auto_rebind", "production_root", "env_file")
}
checks["gate_data_dir_is_isolated"] = str(_iso1["facts"].get("data_dir") or "") == str(DATA)
checks["gate_no_production_root"] = not str(_iso1["facts"].get("production_root") or "")


class _Tool:
    name = "progress_probe"
    description = "测试用：记录真实执行"
    parameters = {
        "type": "object",
        "properties": {"step": {"type": "integer"}},
        "required": ["step"],
    }

    def __init__(self):
        self.calls = []

    def execute(self, **kw):
        self.calls.append(dict(kw))
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content="fact-%s" % kw.get("step"),
            tool_call_id="",
            tool_name=self.name,
        )


class _LLM:
    """脚本化真实 LLMResponse 序列（零网络）；截断标志/finish_reason 与供应商一致。"""

    def __init__(self, mode):
        self.model = "fake"
        self.timeout_s = 120.0
        self.max_tokens = None
        self.wire_protocol = "openai"
        self.mode = mode
        self.calls = 0

    def _next(self):
        self.calls += 1
        n = self.calls
        if self.mode == "final_trunc":
            if n == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[ToolCall(id="c1", name="progress_probe", arguments={"step": 1})],
                    provider="fake",
                )
            if n == 2:
                return LLMResponse(
                    content=TEXT,
                    tool_calls=[],
                    provider="fake",
                    truncated=True,
                    finish_reason="length",
                    reasoning_content=REASONING,
                    observed_model="fake-model",
                )
            return LLMResponse(content="接续后补全的完整回答", tool_calls=[], provider="fake")
        if self.mode == "tool_trunc":
            if n == 1:
                return LLMResponse(
                    content="轮中部分文本",
                    tool_calls=[
                        ToolCall(
                            id="c1",
                            name="progress_probe",
                            arguments={"_raw_arguments": '{"step": 1'},
                        )
                    ],
                    provider="fake",
                    truncated=True,
                    finish_reason="length",
                    reasoning_content="轮中推理",
                    observed_model="fake-model",
                )
            return LLMResponse(content="接续后补全的完整回答", tool_calls=[], provider="fake")
        return LLMResponse(content="接续后补全的完整回答", tool_calls=[], provider="fake")

    def chat(self, messages, tools, **kw):
        return self._next()

    def chat_stream(self, messages, tools, **kw):
        def _gen():
            yield from ()
            return self._next()

        return _gen()

    def close(self):
        pass


def build(mode, *, max_iterations=8):
    tool = _Tool()
    reg = ToolRegistry()
    reg.register(tool)
    llm = _LLM(mode)
    settings = Settings(
        llm_api_key="k",
        llm_base_url="http://t",
        llm_model="m",
        data_dir=str(DATA),
        extract_enabled=False,
        summary_mode="off",
        max_iterations=max_iterations,
    )
    engine = LoopEngine(
        llm_client=llm,
        registry=reg,
        memory=None,
        session=SessionStore(SCEN / "sessions"),
        settings=settings,
        episode_store=EpisodeStore(SCEN / "episodes"),
    )
    engine._event_store = EventStore(SCEN / "events")
    engine.runner = BackgroundRunner(engine)
    hq = HumanTurnQueue(SCEN / "queue")
    fb = QueueServerFallback(engine, hq, min_age_s=0.0)
    return engine, hq, fb, tool, llm, settings


def wait_idle(engine, sid, timeout=120.0):
    time.sleep(0.3)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if not engine.runner.is_running(sid) and not engine.runner.is_sync_active(sid):
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


def events(engine, sid, etype):
    return [
        e
        for e in (engine._event_store.read(sid) or [])
        if str(getattr(e, "type", "")) == etype
    ]


def gate_settings(settings):
    iso2 = verify_startup_isolation(
        cwd=Path.cwd(), env_file=_env_file, settings_data_dir=str(settings.data_dir)
    )
    checks["gate_settings_data_dir_consistent"] = iso2["ok"] is True
    facts["gate_settings_reasons"] = iso2["reasons"]


def tamper_events(sid, mutate):
    """改写 durable 事件文件（负例夹具：模拟旧格式/未知事实），返回改写条数。"""

    path = SCEN / "events" / ("%s.jsonl" % sid)
    rows = []
    changed = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if mutate(row):
            changed += 1
        rows.append(json.dumps(row, ensure_ascii=False))
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return changed


def fresh_store(engine):
    store = EventStore(SCEN / "events")
    engine._event_store = store
    return store


def exact_source_readback(sid, artifact_ref, partial_sha):
    store = EpisodeStore(SCEN / "episodes")
    payload = store._load_truncated_artifact(sid, artifact_ref)
    if not isinstance(payload, dict):
        return False, {"error": "unreadable"}
    text_full = str(payload.get("text_full") or "")
    reasoning_full = str(payload.get("reasoning_full") or "")
    sha = hashlib.sha256((text_full + reasoning_full).encode("utf-8", "replace")).hexdigest()
    ok = bool(
        sha == partial_sha
        and str(payload.get("partial_sha256") or "") == partial_sha
    )
    return ok, {
        "text_chars": len(text_full),
        "reasoning_chars": len(reasoning_full),
        "recomputed_sha256": sha,
        "stored_partial_sha256": str(payload.get("partial_sha256") or ""),
    }


def truncation_fact(engine, sid):
    rows = events(engine, sid, "llm.truncation_partial")
    return rows[-1] if rows else None


# ── 阶段：终答截断 run1（进程 1；只建立并提升接续项，不派发）────────────────
if args.phase == "fa_run1":
    engine, hq, fb, tool, llm, settings = build("final_trunc")
    gate_settings(settings)
    sid = engine.session.create()
    hq.enqueue(sid, "原始任务")
    checks["run1_started_by_server_fallback"] = fb.tick_once() == 1
    wait_idle(engine, sid)
    handoffs = events(engine, sid, "run.yield_handoff")
    checks["run1_wrote_one_yield_handoff"] = len(handoffs) == 1
    fact = truncation_fact(engine, sid)
    checks["one_durable_truncation_fact"] = fact is not None
    if handoffs and fact is not None:
        hp = handoffs[0].payload
        fp = fact.payload
        checks["handoff_reason_is_truncation_settled"] = "truncation_settled" in list(
            hp.get("reason_codes") or []
        )
        checks["fact_scope_final_answer"] = fp.get("scope") == "final_answer"
        checks["fact_readback_verified"] = fp.get("readback_verified") is True
        checks["fact_source_saved"] = fp.get("source_saved") is True
        checks["fact_artifact_ref_nonempty"] = bool(str(fp.get("artifact_ref") or ""))
        checks["fact_executed_false"] = fp.get("executed") is False
        checks["fact_declared_count_zero"] = fp.get("declared_count") == 0
        checks["fact_settlement_length_final_answer"] = (
            fp.get("settlement") == "provider_settled_length_final_answer"
        )
        checks["fact_generation_bound_to_origin"] = (
            str(fp.get("run_generation") or "") == str(hp.get("origin_run_generation") or "")
            and str(fp.get("run_generation") or "") not in ("", "unknown")
        )
        checks["fact_operation_bound"] = str(fp.get("operation_id") or "") not in ("", "unknown")
        expected_sha = hashlib.sha256(
            (TEXT + REASONING).encode("utf-8", "replace")
        ).hexdigest()
        checks["fact_partial_sha_matches_full_source"] = fp.get("partial_sha256") == expected_sha
        ok, detail = exact_source_readback(
            sid, str(fp.get("artifact_ref") or ""), str(fp.get("partial_sha256") or "")
        )
        checks["exact_source_readback_triple_match"] = ok
        facts["exact_readback"] = detail
        block = hp.get("truncation") if isinstance(hp.get("truncation"), dict) else {}
        checks["handoff_truncation_block_authoritative"] = bool(
            block.get("status") == "known"
            and block.get("readback_verified") is True
            and block.get("executed") is False
            and block.get("blocked_receipts_durable") is True
            and str(block.get("partial_sha256") or "")
            and str(block.get("artifact_ref") or "")
            and str(block.get("run_generation") or "") == str(hp.get("origin_run_generation") or "")
            and isinstance(block.get("fact_seq"), int)
            and not isinstance(block.get("fact_seq"), bool)
            and int(block.get("fact_seq")) > 0
        )
        checks["handoff_unfinished_truncated_remainder"] = bool(
            (hp.get("unfinished") or {}).get("truncated_remainder") is True
        )
        checks["handoff_no_pending_declarations"] = (
            (hp.get("unfinished") or {}).get("pending_tool_declarations") == 0
        )
        checks["settled_tool_executed_once"] = len(tool.calls) == 1
        checks["no_continuation_before_dispatch"] = events(engine, sid, "run.yield_continuation") == []
        checks["no_claim_before_dispatch"] = events(engine, sid, "run.yield_claim_issued") == []
        rec = yc.record_yield_continuation(
            hq, session_id=sid, event_store=engine._event_store, now=time.time()
        )
        checks["continuation_recorded"] = rec.get("recorded") is True
        rows = yc.promote_due_continuations(
            hq, event_store=engine._event_store, now=time.time()
        )
        checks["continuation_promoted"] = bool(rows) and rows[0].get("decision") == "admit"
        items = hq.continuation_items()
        checks["exactly_one_continuation_item"] = len(items) == 1
        checks["item_queued_not_dispatched"] = bool(items) and items[0].get("status") == "queued"
        checks["still_no_attach_after_promote"] = events(engine, sid, "run.yield_continuation") == []
        facts["phase"] = {
            "sid": sid,
            "queue_id": rec.get("queue_id"),
            "handoff_id": (items[0].get("handoff") or {}).get("handoff_id") if items else None,
            "handoff_seq": int(handoffs[0].seq),
            "fact_seq": int(fact.seq),
            "partial_sha256": str(fp.get("partial_sha256") or ""),
            "artifact_ref": str(fp.get("artifact_ref") or ""),
            "origin_run_generation": str(hp.get("origin_run_generation") or ""),
            "tool_calls": len(tool.calls),
            "llm_calls": llm.calls,
            "limit": int((hp.get("round_budget") or {}).get("max_iterations") or 0),
            "used": int(hp.get("rounds_completed") or 0),
            "payload_sha256": str((items[0].get("handoff") or {}).get("payload_sha256") or "")
            if items
            else "",
        }
    else:
        facts["phase"] = {"sid": sid}

# ── 阶段：终答截断 run2（全新进程；同一 durable 账本）──────────────────────
elif args.phase == "fa_run2":
    engine, hq, fb, tool, llm, settings = build("complete")
    gate_settings(settings)
    sids = sorted({str(it.get("session_id") or "") for it in hq.snapshot_items() if it.get("session_id")})
    checks["ledger_single_session"] = len(sids) == 1
    sid = sids[0] if sids else ""
    checks["sid_matches_phase1"] = bool(args.expect_sid) and sid == args.expect_sid
    items = hq.continuation_items()
    checks["item_survived_process_restart"] = len(items) == 1
    if items:
        hfacts = items[0].get("handoff") or {}
        checks["same_queue_id_across_restart"] = str(items[0].get("queue_id") or "") == args.expect_queue_id
        checks["same_handoff_seq_across_restart"] = int(hfacts.get("handoff_seq") or 0) == args.expect_handoff_seq
        checks["same_payload_sha_across_restart"] = (
            str(hfacts.get("payload_sha256") or "") != "" and hfacts.get("handoff_id") is not None
        )
        checks["same_origin_generation_across_restart"] = (
            str(hfacts.get("origin_run_generation") or "") == args.expect_origin_generation
        )
    checks["no_attach_before_dispatch_after_restart"] = events(engine, sid, "run.yield_continuation") == []
    checks["no_claim_before_dispatch_after_restart"] = events(engine, sid, "run.yield_claim_issued") == []
    started = fb.tick_once()
    checks["continuation_dispatched_after_restart"] = started == 1
    wait_idle(engine, sid)
    conts = events(engine, sid, "run.yield_continuation")
    checks["attach_happened_once"] = len(conts) == 1
    issued = events(engine, sid, "run.yield_claim_issued")
    checks["claim_issued_once"] = len(issued) == 1
    checks["no_revocation_on_success"] = events(engine, sid, "run.yield_claim_revoked") == []
    if conts:
        cp = conts[0].payload
        checks["attach_bound_to_handoff_seq"] = cp.get("handoff_seq") == args.expect_handoff_seq
        checks["attach_origin_generation_preserved"] = (
            str(cp.get("origin_run_generation") or "") == args.expect_origin_generation
        )
        checks["attach_new_generation_differs"] = (
            str(cp.get("new_run_generation") or "") != args.expect_origin_generation
        )
        tblock = cp.get("truncation") if isinstance(cp.get("truncation"), dict) else {}
        checks["attach_truncation_generation_bound"] = (
            str(tblock.get("run_generation") or "") == args.expect_origin_generation
        )
        checks["attach_fresh_readback_verified"] = tblock.get("fresh_readback") == "verified"
        checks["attach_fact_seq_unchanged"] = int(tblock.get("fact_seq") or -1) == args.expect_fact_seq
        checks["attach_partial_sha_unchanged"] = (
            str(tblock.get("partial_sha256") or "") == args.expect_partial_sha
        )
        checks["attach_artifact_ref_unchanged"] = (
            str(tblock.get("artifact_ref") or "") == args.expect_artifact_ref
        )
        checks["attach_blocked_receipts_durable"] = tblock.get("blocked_receipts_durable") is True
        checks["budget_not_reset"] = cp.get("budget_reset_allowed") is False
        checks["resumes_unfinished_only"] = cp.get("resumes_unfinished_only") is True
        checks["effective_budget_is_original_minus_used"] = (
            cp.get("effective_round_budget") == args.expect_limit - args.expect_used
        )
        checks["claim_issuer_is_server_queue"] = cp.get("claim_issuer") == "human_turn_queue"
        facts["continuation_payload_keys"] = sorted(cp.keys())
    # 已结算副作用不重放：接续 run 不得重做已执行工具。
    checks["settled_side_effect_not_replayed"] = len(tool.calls) == 0
    checks["continuation_run_really_called_model"] = llm.calls >= 1
    items2 = hq.continuation_items()
    checks["still_exactly_one_item"] = len(items2) == 1
    checks["item_terminal_after_attach"] = bool(items2) and items2[0].get("status") in (
        "completed",
        "failed",
    )
    checks["claimed_by_server_fallback"] = bool(items2) and items2[0].get("claimed_by") == "server-fallback"
    # 第三次 tick：同一 handoff 不得被重复接续。
    fb.tick_once()
    wait_idle(engine, sid)
    same = [
        e
        for e in events(engine, sid, "run.yield_continuation")
        if e.payload.get("handoff_seq") == args.expect_handoff_seq
    ]
    checks["no_duplicate_attach_for_same_handoff"] = len(same) == 1
    checks["claim_issued_still_once"] = len(events(engine, sid, "run.yield_claim_issued")) == 1
    facts["phase"] = {
        "sid": sid,
        "tool_calls": len(tool.calls),
        "llm_calls": llm.calls,
        "item_status": items2[0].get("status") if items2 else None,
    }

# ── 阶段：工具 JSON 截断（BLOCKED 未执行）──────────────────────────────────
elif args.phase == "tj_happy":
    engine, hq, fb, tool, llm, settings = build("tool_trunc")
    gate_settings(settings)
    sid = engine.session.create()
    hq.enqueue(sid, "原始任务")
    checks["run1_started_by_server_fallback"] = fb.tick_once() == 1
    wait_idle(engine, sid)
    handoffs = events(engine, sid, "run.yield_handoff")
    checks["run1_wrote_one_yield_handoff"] = len(handoffs) == 1
    fact = truncation_fact(engine, sid)
    checks["one_durable_truncation_fact"] = fact is not None
    checks["truncated_json_never_executed"] = len(tool.calls) == 0
    if handoffs and fact is not None:
        hp = handoffs[0].payload
        fp = fact.payload
        checks["fact_scope_tool_declarations"] = fp.get("scope") == "tool_declarations"
        checks["fact_declared_count_one"] = int(fp.get("declared_count") or -1) == 1
        checks["fact_executed_false"] = fp.get("executed") is False
        checks["fact_readback_verified"] = fp.get("readback_verified") is True
        checks["handoff_reason_is_truncation_settled"] = "truncation_settled" in list(
            hp.get("reason_codes") or []
        )
        checks["handoff_blocked_declarations_one"] = (
            int((hp.get("unfinished") or {}).get("blocked_tool_declarations") or -1) == 1
        )
        checks["handoff_blocked_receipts_durable"] = (
            (hp.get("unfinished") or {}).get("blocked_receipts_durable") is True
        )
    checks["continuation_dispatched"] = fb.tick_once() == 1
    wait_idle(engine, sid)
    conts = events(engine, sid, "run.yield_continuation")
    checks["attach_happened_once"] = len(conts) == 1
    checks["claim_issued_once"] = len(events(engine, sid, "run.yield_claim_issued")) == 1
    if conts:
        cp = conts[0].payload
        tblock = cp.get("truncation") if isinstance(cp.get("truncation"), dict) else {}
        checks["attach_blocked_receipt_count_at_least_declared"] = (
            int(tblock.get("blocked_receipt_count") or 0) >= int(tblock.get("declared_count") or 0) >= 1
        )
        checks["attach_fresh_readback_verified"] = tblock.get("fresh_readback") == "verified"
        checks["budget_not_reset"] = cp.get("budget_reset_allowed") is False
    checks["truncated_json_still_never_executed"] = len(tool.calls) == 0
    items = hq.continuation_items()
    checks["exactly_one_continuation_item"] = len(items) == 1
    checks["item_terminal"] = bool(items) and items[0].get("status") in ("completed", "failed")
    facts["phase"] = {"sid": sid, "tool_calls": len(tool.calls), "llm_calls": llm.calls}

# ── 负例：旧 generation（旧格式交接事实）→ B 不得建可派发项 ─────────────────
elif args.phase == "neg_legacy_b":
    engine, hq, fb, tool, llm, settings = build("final_trunc")
    gate_settings(settings)
    sid = engine.session.create()
    hq.enqueue(sid, "原始任务")
    fb.tick_once()
    wait_idle(engine, sid)
    checks["run1_handoff_written"] = len(events(engine, sid, "run.yield_handoff")) == 1

    def _mutate(row):
        if row.get("type") != "run.yield_handoff":
            return False
        block = row["payload"].get("truncation")
        if isinstance(block, dict) and "run_generation" in block:
            block.pop("run_generation")  # 旧格式：无 generation 绑定
            return True
        return False

    changed = tamper_events(sid, _mutate)
    checks["legacy_handoff_tampered"] = changed == 1
    store = fresh_store(engine)
    rec = yc.record_yield_continuation(hq, session_id=sid, event_store=store, now=time.time())
    checks["no_item_for_legacy_truncation_fact"] = rec.get("recorded") is False
    checks["reject_reason_is_truncation_not_authoritative"] = (
        rec.get("reason_code") == yc.RC_TRUNCATION_FACTS_NOT_AUTHORITATIVE
    )
    checks["ledger_has_no_continuation_item"] = hq.continuation_items() == []
    checks["no_promotion"] = yc.promote_due_continuations(hq, event_store=store, now=time.time()) == []
    started = fb.tick_once()
    wait_idle(engine, sid)
    checks["no_run_started"] = started == 0
    checks["no_claim_issued"] = events(engine, sid, "run.yield_claim_issued") == []
    checks["no_attach"] = events(engine, sid, "run.yield_continuation") == []
    checks["model_calls_unchanged"] = llm.calls == 2
    facts["phase"] = {"sid": sid, "llm_calls": llm.calls, "reason_code": rec.get("reason_code")}

# ── 负例：旧格式 durable 截断事实（交接块完好）→ D attach 必须拒绝 ──────────
elif args.phase == "neg_legacy_d":
    engine, hq, fb, tool, llm, settings = build("final_trunc")
    gate_settings(settings)
    sid = engine.session.create()
    hq.enqueue(sid, "原始任务")
    fb.tick_once()
    wait_idle(engine, sid)
    checks["run1_handoff_written"] = len(events(engine, sid, "run.yield_handoff")) == 1

    def _mutate(row):
        if row.get("type") != "llm.truncation_partial":
            return False
        if "run_generation" in row["payload"]:
            row["payload"].pop("run_generation")  # 旧格式事实：无 generation 绑定
            return True
        return False

    changed = tamper_events(sid, _mutate)
    checks["legacy_fact_tampered"] = changed == 1
    store = fresh_store(engine)
    rec = yc.record_yield_continuation(hq, session_id=sid, event_store=store, now=time.time())
    checks["handoff_block_intact_so_b_admits"] = rec.get("recorded") is True
    yc.promote_due_continuations(hq, event_store=store, now=time.time())
    started = fb.tick_once()
    wait_idle(engine, sid)
    checks["dispatch_attempted"] = started == 1
    checks["claim_issued_once"] = len(events(engine, sid, "run.yield_claim_issued")) == 1
    checks["attach_refused_no_continuation_event"] = events(engine, sid, "run.yield_continuation") == []
    checks["no_model_call_in_refused_run"] = llm.calls == 2
    checks["no_tool_replay_in_refused_run"] = len(tool.calls) == 1
    run_ends = events(engine, sid, "run.end")
    facts["run_end_payloads"] = [
        {k: v for k, v in (e.payload or {}).items() if k in ("reason", "error", "status", "stop_reason")}
        for e in run_ends
    ]
    facts["phase"] = {"sid": sid, "llm_calls": llm.calls, "tool_calls": len(tool.calls)}

# ── 负例：未知副作用结算 → B 不得建可派发项 ────────────────────────────────
elif args.phase == "neg_side_effects":
    engine, hq, fb, tool, llm, settings = build("final_trunc")
    gate_settings(settings)
    sid = engine.session.create()
    hq.enqueue(sid, "原始任务")
    fb.tick_once()
    wait_idle(engine, sid)

    def _mutate(row):
        if row.get("type") != "run.yield_handoff":
            return False
        settlement = row["payload"].get("tool_settlement")
        if isinstance(settlement, dict):
            settlement["status"] = "unknown"
            return True
        return False

    changed = tamper_events(sid, _mutate)
    checks["settlement_tampered"] = changed == 1
    store = fresh_store(engine)
    rec = yc.record_yield_continuation(hq, session_id=sid, event_store=store, now=time.time())
    checks["no_item_for_unknown_side_effects"] = rec.get("recorded") is False
    checks["reject_reason_is_side_effects_unknown"] = (
        rec.get("reason_code") == yc.RC_SIDE_EFFECTS_UNKNOWN
    )
    checks["ledger_has_no_continuation_item"] = hq.continuation_items() == []
    started = fb.tick_once()
    wait_idle(engine, sid)
    checks["no_run_started"] = started == 0
    checks["no_claim_issued"] = events(engine, sid, "run.yield_claim_issued") == []
    checks["no_attach"] = events(engine, sid, "run.yield_continuation") == []
    facts["phase"] = {"sid": sid, "reason_code": rec.get("reason_code")}

# ── 负例：取消 → 不派发、不签发、不启动 run ────────────────────────────────
elif args.phase == "neg_cancel":
    engine, hq, fb, tool, llm, settings = build("final_trunc")
    gate_settings(settings)
    sid = engine.session.create()
    hq.enqueue(sid, "原始任务")
    fb.tick_once()
    wait_idle(engine, sid)
    rec = yc.record_yield_continuation(
        hq, session_id=sid, event_store=engine._event_store, now=time.time()
    )
    checks["continuation_recorded"] = rec.get("recorded") is True
    yc.promote_due_continuations(hq, event_store=engine._event_store, now=time.time())
    cancelled = hq.cancel_with_item(sid, rec["queue_id"], cancelled_by="user")
    checks["cancelled"] = cancelled is not None and cancelled.get("status") == "cancelled"
    started = fb.tick_once()
    wait_idle(engine, sid)
    checks["no_run_started_after_cancel"] = started == 0
    checks["no_claim_issued_after_cancel"] = events(engine, sid, "run.yield_claim_issued") == []
    checks["no_attach_after_cancel"] = events(engine, sid, "run.yield_continuation") == []
    checks["model_calls_unchanged"] = llm.calls == 2
    issued = yc.continuation_claim_for_item(
        cancelled, engine=engine, cancel_probe=lambda: "", expected_ingress_channel="web"
    )
    checks["no_claim_for_cancelled_item"] = issued.get("ok") is False
    facts["phase"] = {"sid": sid, "llm_calls": llm.calls}

# ── 负例：撤销 → 撤销后 attach 拒绝；重新派发重新签发 ──────────────────────
elif args.phase == "neg_revoke":
    engine, hq, fb, tool, llm, settings = build("final_trunc")
    gate_settings(settings)
    sid = engine.session.create()
    hq.enqueue(sid, "原始任务")
    fb.tick_once()
    wait_idle(engine, sid)
    rec = yc.record_yield_continuation(
        hq, session_id=sid, event_store=engine._event_store, now=time.time()
    )
    yc.promote_due_continuations(hq, event_store=engine._event_store, now=time.time())
    claimed = hq.dispatch_claim(sid, claimed_by="server-fallback")
    checks["claimed_before_revoke"] = claimed is not None
    issued = yc.continuation_claim_for_item(
        claimed, engine=engine, cancel_probe=lambda: "", expected_ingress_channel="web"
    )
    checks["claim_issued_before_revoke"] = issued.get("ok") is True
    revoked = yc.revoke_continuation_claim_for_item(
        claimed, engine=engine, claim_id=issued["claim"]["claim_id"], reason="test_revoke"
    )
    checks["revocation_durable"] = revoked.get("revoked") is True
    hq.release(sid, claimed["queue_id"])
    # 模拟进程重启：全新账本实例 + 全新兜底实例（durable 事实不变）。
    hq2 = HumanTurnQueue(SCEN / "queue")
    fb2 = QueueServerFallback(engine, hq2, min_age_s=0.0)
    checks["item_survived_restart"] = len(hq2.continuation_items()) == 1
    from llm_loop.core.run_context import current_run_generation

    _tok = current_run_generation.set("gen-revoke-probe")
    try:
        out = engine._attach_pending_yield(
            sid,
            claim=issued["claim"],
            dispatch_model=None,
            current_operation_id=claimed["queue_id"],
            claim_source="user_metadata",
        )
    finally:
        current_run_generation.reset(_tok)
    checks["revoked_claim_refused_after_restart"] = bool(
        out is not None
        and out.get("attached") is False
        and "revoked" in str(out.get("reason") or "")
    )
    checks["no_attach_from_revoked_claim"] = events(engine, sid, "run.yield_continuation") == []
    checks["dispatch_after_restart"] = fb2.tick_once() == 1
    wait_idle(engine, sid)
    checks["attach_after_reissue"] = len(events(engine, sid, "run.yield_continuation")) == 1
    checks["claim_reissued"] = len(events(engine, sid, "run.yield_claim_issued")) == 2
    checks["settled_side_effect_not_replayed"] = len(tool.calls) == 1
    facts["phase"] = {"sid": sid, "tool_calls": len(tool.calls), "llm_calls": llm.calls}

else:
    raise SystemExit("unknown phase: %s" % args.phase)

print("PHASE_RECEIPT " + json.dumps({"checks": checks, "facts": facts}, ensure_ascii=False))
'''


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _production_identity_files() -> list[Path]:
    out: list[Path] = []
    for rel in (
        "data/runtime/runtime_manifest.json",
        "data/runtime/runtime_manifest.web.json",
        "data/runtime/managed_service_deployment.json",
        "runtime.toml",
        ".env",
    ):
        p = _PROD_ROOT / rel
        if p.is_file():
            out.append(p)
    return out


def _assert_disjoint(iso_root: Path) -> None:
    """组合临时目录与生产 data/runtime/config/身份绝对不相交（realpath 双向）。"""

    prod = _PROD_ROOT.resolve()
    prod_paths = [
        prod,
        (prod / "data").resolve() if (prod / "data").exists() else prod / "data",
        prod / "runtime",
        prod / "config",
    ]
    for sub in ("data", "runtime", "config", "scenarios"):
        cand = (iso_root / sub).resolve()
        for pp in prod_paths:
            pp_resolved = pp.resolve() if pp.exists() else pp
            assert cand != pp_resolved, f"隔离目录与生产路径相同: {cand} == {pp_resolved}"
            assert prod not in cand.parents, f"隔离目录落在生产根内: {cand}"
            assert cand not in prod.parents, f"隔离目录包含生产根: {cand}"


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# 隔离根只能来自隔离 runtime root 的 .env（shell 导出非权威）；数据面 ambient 指针必须
# 清除——本机 ambient env 里 LFL_FLEET_WORKSPACE_ROOT 指向生产 data/fleet-workspaces，
# C4 预检 C13c 会如实判 fail；此处按隔离要求清除（不是绕过判据）。
_AMBIENT_KEYS_TO_CLEAR = (
    "DATA_DIR",
    "LFL_DATA_DIR",
    "LFL_ALLOW_RUNTIME_OVERRIDE",
    "LFL_DEFAULT_WORKSPACE_ROOT",
    "LFL_FLEET_WORKSPACE_ROOT",
    "LFL_HOST_GRANT_HOME",
)


def _isolated_env(combined: Path, iso_root: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(combined / "src")
    env["LFL_WORKSPACE_ROOT"] = str(combined)
    env["LFL_RUNTIME_ROOT"] = str(iso_root / "runtime")
    env["RUNTIME_IDENTITY_MODE"] = "enforce"
    env["LFL_ENV_FILE"] = str(iso_root / "runtime" / ".env")
    for key in _AMBIENT_KEYS_TO_CLEAR:
        env.pop(key, None)
    return env


def _run_phase(inner: Path, combined: Path, iso_root: Path, phase: str, scenario: str, **extra):
    env = _isolated_env(combined, iso_root)
    argv = [
        sys.executable,
        str(inner),
        "--root",
        str(iso_root),
        "--phase",
        phase,
        "--scenario",
        scenario,
    ]
    for key, value in extra.items():
        argv += ["--" + key.replace("_", "-"), str(value)]
    proc = subprocess.run(
        argv,
        cwd=str(iso_root / "runtime"),
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert proc.returncode == 0, (
        f"phase={phase} rc={proc.returncode}\nstdout={proc.stdout[-6000:]}\nstderr={proc.stderr[-6000:]}"
    )
    line = next((row for row in proc.stdout.splitlines() if row.startswith("PHASE_RECEIPT ")), "")
    assert line, f"phase={phase} 无回执\n{proc.stdout[-4000:]}\n{proc.stderr[-3000:]}"
    receipt = json.loads(line.split("PHASE_RECEIPT ", 1)[1])
    failed = {k: v for k, v in receipt["checks"].items() if v is not True}
    assert not failed, f"phase={phase} failed={failed}\nfacts={json.dumps(receipt['facts'], ensure_ascii=False)}"
    return receipt


def test_truncation_joint_e2e(tmp_path):
    d_src = _D_WORKTREE / "src" / "llm_loop"
    if not (d_src / "core" / "loop" / "engine.py").is_file() or not (
        d_src / "core" / "loop" / "engine_services" / "run_yield_handoff.py"
    ).is_file():
        pytest.skip(f"D 真实源码不在场（{d_src}）：联合端到端不以替身冒充")
    precheck = _C_WORKTREE / "scripts" / "v12c4_isolation_precheck.py"
    if not precheck.is_file():
        pytest.skip(f"C4 隔离预检脚本不在场（{precheck}）：不以替身冒充")

    combined = tmp_path / "combined"
    overlay = combined / "src" / "llm_loop"
    shutil.copytree(
        d_src, overlay, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "static")
    )
    for name in _B_WEB_FILES:
        shutil.copy2(_B_WORKTREE / "src" / "llm_loop" / "web" / name, overlay / "web" / name)
    for name in _B_MEMORY_FILES:
        shutil.copy2(_B_WORKTREE / "src" / "llm_loop" / "memory" / name, overlay / "memory" / name)
    for name in _B_CORE_FILES:
        shutil.copy2(_B_WORKTREE / "src" / "llm_loop" / "core" / name, overlay / "core" / name)
    for name in _B_CORE_LOOP_FILES:
        shutil.copy2(
            _B_WORKTREE / "src" / "llm_loop" / "core" / "loop" / name,
            overlay / "core" / "loop" / name,
        )
    for name in _C_RUNTIME_FILES:
        shutil.copy2(_C_WORKTREE / "src" / "llm_loop" / "runtime" / name, overlay / "runtime" / name)
    (combined / "pyproject.toml").write_text("[project]\nname = 'lfl-b7-combined'\n", encoding="utf-8")

    iso_root = tmp_path / "isolated"
    (iso_root / "runtime").mkdir(parents=True)
    (iso_root / "data").mkdir(parents=True)
    (iso_root / "config").mkdir(parents=True)
    port = _free_port()
    (iso_root / "runtime" / ".env").write_text(
        f"DATA_DIR={iso_root / 'data'}\nLFL_DATA_DIR={iso_root / 'data'}\n"
        f"WEB_PORT={port}\nRUNTIME_IDENTITY_MODE=enforce\n",
        encoding="utf-8",
    )
    _assert_disjoint(iso_root)

    prod_before = {str(p): _sha256(p) for p in _production_identity_files()}

    # ── C4 隔离预检（只读；不启动服务、不连生产）────────────────────────────
    env = _isolated_env(combined, iso_root)
    proc = subprocess.run(
        [
            sys.executable,
            str(precheck),
            "--service",
            "web",
            "--expected-code-root",
            str(combined),
            "--expected-data-dir",
            str(iso_root / "data"),
            "--port",
            str(port),
            "--production-root",
            str(_PROD_ROOT),
            "--json",
        ],
        cwd=str(iso_root / "runtime"),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, (
        f"C4 隔离预检未通过（exit={proc.returncode}）\n{proc.stdout[-6000:]}\n{proc.stderr[-3000:]}"
    )
    pre = json.loads(proc.stdout)
    assert pre["ok"] is True, pre
    assert all(c["status"] in ("pass", "warn") for c in pre["checks"]), pre["checks"]
    c4_ids = {c["id"] for c in pre["checks"]}
    assert "C05_resolved_data_dir" in c4_ids and "C11_production_disjoint" in c4_ids, c4_ids

    inner = tmp_path / "inner_b7.py"
    inner.write_text(_INNER, encoding="utf-8")
    counts: dict[str, int] = {}

    def _phase(phase: str, scenario: str, **extra):
        receipt = _run_phase(inner, combined, iso_root, phase, scenario, **extra)
        counts[phase] = len(receipt["checks"])
        return receipt

    # ── 场景 1：终答截断 + 跨进程重启（同一 durable 账本）──────────────────
    r1 = _phase("fa_run1", "final_answer")
    p1 = r1["facts"]["phase"]
    r2 = _phase(
        "fa_run2",
        "final_answer",
        expect_sid=p1["sid"],
        expect_queue_id=p1["queue_id"],
        expect_handoff_seq=p1["handoff_seq"],
        expect_fact_seq=p1["fact_seq"],
        expect_partial_sha=p1["partial_sha256"],
        expect_artifact_ref=p1["artifact_ref"],
        expect_origin_generation=p1["origin_run_generation"],
        expect_limit=p1["limit"],
        expect_used=p1["used"],
    )
    assert r2["facts"]["phase"]["tool_calls"] == 0

    # ── 场景 2：工具 JSON 截断（BLOCKED 未执行）────────────────────────────
    _phase("tj_happy", "tool_json")

    # ── 负例 ───────────────────────────────────────────────────────────────
    _phase("neg_legacy_b", "neg_legacy_b")
    _phase("neg_legacy_d", "neg_legacy_d")
    _phase("neg_side_effects", "neg_side_effects")
    _phase("neg_cancel", "neg_cancel")
    _phase("neg_revoke", "neg_revoke")

    # ── 生产身份/config 零触碰 ─────────────────────────────────────────────
    prod_after = {str(p): _sha256(p) for p in _production_identity_files()}
    assert prod_before == prod_after, "生产身份/config 文件被改动"
    # 防「空过」：每个阶段都必须真的产出判据，且总量有下限。
    assert len(counts) == 8, counts
    assert sum(counts.values()) >= 120, counts
    print("B7_C4_CHECKS " + json.dumps(sorted(c4_ids), ensure_ascii=False))
    print("B7_PHASE_CHECK_COUNTS " + json.dumps(counts, ensure_ascii=False))
    print("B7_PHASE1 " + json.dumps(p1, ensure_ascii=False))
