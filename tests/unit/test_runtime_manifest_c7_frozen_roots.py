"""V12-C7：scheduler 冻结写方根 + checked 入口「授权落盘先于观测/基线」定向正反例。

只覆盖本轮两个已实证缺口（假根探针证据见 C7 报告），不重复 C3/C4/C6 已有覆盖：

1. ``core/scheduler.py`` 在 import 时冻结 ``_SCHEDULE_PATH``（:33）并绑定为
   ``ScheduleStore.__init__`` 默认参数（:387）。模块**已加载**时，实际落盘面由导入时
   事实决定，与按当前 env 重新解析的 ``scheduler_snapshot`` 视图可能分裂——
   探针实测：分裂时旧 F3 返回**零原因**，而无参 ``ScheduleStore()`` 仍把
   ``schedule.json`` 写进导入时根。已加载 ⇒ 必须登记冻结事实（只读 ``sys.modules``，
   不为探测 import）；未加载 ⇒ 仍按真实解析契约，不新增视图。
2. checked 入口旧序为「初次授权 → audit 探测 / knowledge baseline → 写时复授权落盘」，
   写时翻转被拒时目标根已留下持久写（探针实测 ``audit/``、``audit/tool_execution/``）。
   新序：授权落盘（含写时复授权）**先于**观测/基线；观测事实经第二次授权落盘回写。

全部事实来自临时目录；绝不启动服务、不碰生产 manifest。
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

from llm_loop.runtime import manifest as manifest_mod
from llm_loop.runtime.manifest import (
    write_runtime_manifest_checked,
    writer_root_gate,
    writer_root_reasons,
    writer_root_views,
)

_KNOWLEDGE_KEYS = (
    "EXPERIENCES_DIR", "METHODS_DIR", "METHOD_SEED_DIR", "SKILLS_DIR", "DOCS_DIR",
)
_SCHEDULER_KEY = "llm_loop.core.scheduler"


def _tree(root: Path) -> list:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*")) if root.exists() else []


def _files(root: Path) -> list:
    return [p for p in _tree(root) if (root / p).is_file()]


def _isolate(monkeypatch, root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(root))
    monkeypatch.setenv("LFL_DATA_DIR", str(root))
    for key in _KNOWLEDGE_KEYS:
        monkeypatch.setenv(key, str(root / key.lower()))
    for key in ("LLM_PAYLOAD_TRACE_PATH", "LFL_CONTENT_HMAC_KEY_FILE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(manifest_mod, "_scheduler_root", lambda _values: root.resolve())


def _stub_scheduler(monkeypatch, frozen: Path | None) -> None:
    """向 ``sys.modules`` 注入**冻结事实**桩（不 import 真实 scheduler，无副作用）。"""
    if frozen is None:
        monkeypatch.setitem(sys.modules, _SCHEDULER_KEY, types.SimpleNamespace())
        return

    class ScheduleStore:  # noqa: D401 — 桩：仅提供默认参数事实
        def __init__(self, path=frozen):
            self._path = path

    monkeypatch.setitem(
        sys.modules, _SCHEDULER_KEY,
        types.SimpleNamespace(_SCHEDULE_PATH=frozen, ScheduleStore=ScheduleStore),
    )


# ---------------- 冻结写方根：正反例 ----------------


def test_not_loaded_scheduler_registers_no_materialized_view(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    monkeypatch.delitem(sys.modules, _SCHEDULER_KEY, raising=False)

    names = {v["view"] for v in writer_root_views()}
    assert "scheduler_snapshot" in names
    assert not {n for n in names if n.startswith("scheduler_materialized")}, names


def test_materialized_split_denied_for_isolated_instance(monkeypatch, tmp_path):
    """已加载 + 冻结根 ≠ 授权根 ⇒ 隔离实例必须拒（探针 RED 的正向钉住）。"""
    cand, frozen_root = tmp_path / "cand", tmp_path / "frozen"
    _isolate(monkeypatch, cand)
    _stub_scheduler(monkeypatch, frozen_root / "schedule.json")

    views = {v["view"]: v for v in writer_root_views()}
    assert views["scheduler_materialized_store"]["root"] == str(frozen_root.resolve())
    assert views["scheduler_materialized_attr"]["root"] == str(frozen_root.resolve())

    reasons = writer_root_reasons({}, cand)
    assert any(r.startswith("writer_root_mismatch view=scheduler_materialized_store")
               for r in reasons), reasons
    assert any(r.startswith("writer_root_mismatch view=scheduler_materialized_attr")
               for r in reasons), reasons

    gate_reasons, gate_diagnostics = writer_root_gate({"service": "unit-test"}, cand)
    assert gate_reasons and gate_diagnostics == []


def test_materialized_match_is_not_blocked(monkeypatch, tmp_path):
    """冻结根 == 授权根 ⇒ 不得误拦（正常受管/隔离启动）。"""
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    _stub_scheduler(monkeypatch, root / "schedule.json")

    reasons = writer_root_reasons({}, root)
    assert not [r for r in reasons if "scheduler" in r], reasons
    gate_reasons, gate_diagnostics = writer_root_gate({"service": "unit-test"}, root)
    assert gate_reasons == [] and gate_diagnostics == []


def test_materialized_unknown_fact_is_denial(monkeypatch, tmp_path):
    """模块已加载但冻结事实不可读 ⇒ 未知即拒（fail-closed）。"""
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    _stub_scheduler(monkeypatch, None)

    reasons = writer_root_reasons({}, root)
    assert any(r.startswith("writer_root_unknown view=scheduler_materialized_store")
               for r in reasons), reasons


def test_managed_bound_materialized_split_is_diagnostic_only(monkeypatch, tmp_path):
    """受管绑定实例：冻结分裂只进诊断，不误拦合法受管双根/升级入口，不静默重绑。"""
    root, frozen_root = tmp_path / "prod", tmp_path / "frozen"
    rt = root / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    (rt / "managed_service_deployment.json").write_text(
        json.dumps({"deployment_id": "d1", "generation": 1,
                    "code_root": str(root), "runtime_root": str(root)}),
        encoding="utf-8",
    )
    _isolate(monkeypatch, root)
    _stub_scheduler(monkeypatch, frozen_root / "schedule.json")
    bound = {"service": "web", "workspace_root": str(root), "runtime_root": str(root)}

    reasons, diagnostics = writer_root_gate(bound, root)
    assert reasons == [], reasons
    assert diagnostics and all("explicit_migration_required" in d for d in diagnostics)
    assert all("no_silent_rebind" in d for d in diagnostics)


# ---------------- checked 入口：授权落盘先于观测/基线 ----------------


def _flip_on_nth_auth(monkeypatch, n: int) -> dict:
    calls = {"n": 0}

    def auth(_manifest, _data_dir):
        calls["n"] += 1
        if calls["n"] == n:
            return ["simulated_write_time_flip pid=999 state=unknown"]
        return []

    monkeypatch.setattr(manifest_mod, "authorize_manifest_write", auth)
    return calls


def test_write_time_flip_leaves_zero_persistent_writes(monkeypatch, tmp_path):
    """写时复授权翻转（第 2 次授权）⇒ 拒绝且目标根零持久写。"""
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    monkeypatch.delitem(sys.modules, _SCHEDULER_KEY, raising=False)
    calls = _flip_on_nth_auth(monkeypatch, 2)
    import llm_loop.runtime.audit_health as ah
    import llm_loop.runtime.knowledge_health as kh

    probed: list = []
    monkeypatch.setattr(ah, "probe_audit_write", lambda *a, **k: probed.append("audit"))
    monkeypatch.setattr(kh, "ensure_knowledge_baseline", lambda *a, **k: probed.append("baseline"))
    monkeypatch.setattr(kh, "write_recovery_receipt", lambda *a, **k: probed.append("receipt"))

    outcome = write_runtime_manifest_checked("unit-test", data_dir=root)

    assert outcome.denied is True
    assert outcome.path is None
    assert any("simulated_write_time_flip" in r for r in outcome.reasons), outcome.reasons
    assert calls["n"] == 2
    assert probed == [], f"授权落盘被拒前不得 probe/baseline/receipt: {probed}"
    assert _tree(root) == [], f"拒绝路径必须零持久写: {_tree(root)}"


def test_health_write_flip_denies_without_baseline_or_receipt(monkeypatch, tmp_path):
    """观测回写（第 3 次授权）翻转 ⇒ 拒绝；残留仅限 audit 探测空目录，无文件内容。"""
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    monkeypatch.delitem(sys.modules, _SCHEDULER_KEY, raising=False)
    calls = _flip_on_nth_auth(monkeypatch, 3)
    import llm_loop.runtime.knowledge_health as kh

    receipt: list = []
    monkeypatch.setattr(kh, "write_recovery_receipt", lambda *a, **k: receipt.append("receipt"))

    outcome = write_runtime_manifest_checked("unit-test", data_dir=root)

    assert outcome.denied is True
    assert outcome.path is None
    assert calls["n"] == 3
    assert receipt == [], "观测回写被拒后不得再写 recovery receipt"
    # 边界（如实记录）：第一次授权落盘已成功，manifest #1 留在盘上；除此之外只允许
    # audit 写探测留下的**空目录**，不得有 baseline / receipt 等任何内容写。
    assert _files(root) == ["runtime/runtime_manifest.json"], _files(root)
    assert set(_tree(root)) <= {
        "audit", "audit/tool_execution", "runtime", "runtime/runtime_manifest.json",
    }, _tree(root)
    assert not list(root.rglob("knowledge_baseline.json")), "拒绝路径不得写 knowledge baseline"


def test_health_facts_persisted_after_authorized_write(monkeypatch, tmp_path):
    """正例：授权落盘 → 观测 → 第二次授权落盘，manifest 仍带 audit_write_health。"""
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    monkeypatch.delitem(sys.modules, _SCHEDULER_KEY, raising=False)

    outcome = write_runtime_manifest_checked("unit-test", data_dir=root)

    assert outcome.denied is False, outcome.reasons
    assert outcome.persisted is True
    persisted = json.loads(Path(outcome.path).read_text(encoding="utf-8"))
    assert "audit_write_health" in persisted, sorted(persisted)
