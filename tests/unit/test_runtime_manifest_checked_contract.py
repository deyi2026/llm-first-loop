"""V12-C6：write_runtime_manifest_checked 契约 + F3 写方根门（定向正反例）。

只覆盖本次受影响契约，不重复 C3/C4 已有证据：
  - 授权/目标拒绝（含写时翻转、未知身份、存活/不可判定持有者）⇒ 必须拒启动，
    且拒绝前**零生产数据副作用**（不 probe audit、不写 knowledge baseline、
    不落 manifest、不写 recovery receipt）；
  - 普通观测 I/O 故障 ⇒ failure（R3 可观测 fail-open），不得被当成拒绝；
  - F3：隔离实例所有激活写方根必须等于授权根、未知即拒；受管绑定实例只诊断
    （明确迁移理由，不静默重绑、不无依据误拦生产/升级入口）；
  - 旧调用 write_runtime_manifest 语义不变（兼容）。

绝不启动任何服务、不碰生产 manifest（正向用例断言生产 manifest sha256 不变）。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from llm_loop.runtime import manifest as manifest_mod
from llm_loop.runtime.manifest import (
    RuntimeManifestOutcome,
    write_runtime_manifest,
    write_runtime_manifest_checked,
    writer_root_gate,
    writer_root_reasons,
    writer_root_views,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PROD_MANIFEST = _REPO_ROOT / "data" / "runtime" / "runtime_manifest.json"
_KNOWLEDGE_KEYS = (
    "EXPERIENCES_DIR", "METHODS_DIR", "METHOD_SEED_DIR", "SKILLS_DIR", "DOCS_DIR",
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def _isolate(monkeypatch, root: Path, *, lfl_root: Path | None = None) -> None:
    """把全部写方视图锚到 root（LFL_DATA_DIR 可单独指向别处以复现分裂）。"""
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(root))
    monkeypatch.setenv("LFL_DATA_DIR", str(lfl_root if lfl_root is not None else root))
    for key in _KNOWLEDGE_KEYS:
        monkeypatch.setenv(key, str(root / key.lower()))
    for key in ("LLM_PAYLOAD_TRACE_PATH", "LFL_CONTENT_HMAC_KEY_FILE"):
        monkeypatch.delenv(key, raising=False)
    # scheduler 走已解析配置视图；测试里钉住以避免仓库 runtime.toml 干扰确定性。
    monkeypatch.setattr(manifest_mod, "_scheduler_root", lambda _values: root.resolve())
    # V12-C7：已加载 scheduler 的冻结事实是**进程全局**的；本组用例不引入该模块，
    # 显式钉空以免同进程其它测试的 import 事实污染判定（冻结事实另有专测覆盖）。
    monkeypatch.setattr(manifest_mod, "_scheduler_materialized_roots", lambda: [])


def _tree(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*")) if root.exists() else []


def _spawn_live() -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", "llm_loop"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return proc


# ---------------- 正例：合法隔离实例 ----------------


def test_checked_persists_when_all_writer_roots_consistent(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    before = _sha(_PROD_MANIFEST)

    outcome = write_runtime_manifest_checked("unit-test")

    assert isinstance(outcome, RuntimeManifestOutcome)
    assert outcome.denied is False, outcome.reasons
    assert outcome.persisted is True
    assert outcome.path is not None and Path(outcome.path).is_file()
    assert "unit-test" in Path(outcome.path).read_text(encoding="utf-8")
    assert _sha(_PROD_MANIFEST) == before, "生产 manifest 不得被触碰"


def test_io_failure_is_fail_open_not_denial(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    calls: list[str] = []
    monkeypatch.setattr(
        manifest_mod, "write_manifest_checked",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk full")),
    )
    import llm_loop.runtime.knowledge_health as kh

    monkeypatch.setattr(
        kh, "write_recovery_receipt",
        lambda *a, **k: calls.append("receipt"),
    )

    outcome = write_runtime_manifest_checked("unit-test")

    assert outcome.denied is False, outcome.reasons
    assert outcome.path is None
    assert outcome.failure and "manifest_write" in outcome.failure
    assert calls == ["receipt"], "非拒绝路径仍应写 recovery receipt"


# ---------------- 反例：拒绝必须拒启动且零副作用 ----------------


def test_lfl_data_dir_pointing_elsewhere_denies_with_zero_side_effects(monkeypatch, tmp_path):
    """C5 S4 复现：DATA_DIR=候选根 + LFL_DATA_DIR=另一根 → 必须拒启动。"""
    cand, other = tmp_path / "cand", tmp_path / "other"
    _isolate(monkeypatch, cand, lfl_root=other)
    other.mkdir(parents=True, exist_ok=True)

    outcome = write_runtime_manifest_checked("unit-test")

    assert outcome.denied is True
    assert outcome.path is None
    assert any(r.startswith("writer_root_mismatch view=lfl_data_dir_env") for r in outcome.reasons), outcome.reasons
    assert _tree(cand) == [], f"拒绝前不得有任何副作用: {_tree(cand)}"
    assert _tree(other) == [], f"不得写入 LFL_DATA_DIR 指向的根: {_tree(other)}"


def test_no_audit_probe_or_baseline_before_authorization(monkeypatch, tmp_path):
    cand, other = tmp_path / "cand", tmp_path / "other"
    _isolate(monkeypatch, cand, lfl_root=other)
    other.mkdir(parents=True, exist_ok=True)
    import llm_loop.runtime.audit_health as ah
    import llm_loop.runtime.knowledge_health as kh

    probed: list[str] = []
    monkeypatch.setattr(ah, "probe_audit_write", lambda *a, **k: probed.append("audit"))
    monkeypatch.setattr(kh, "ensure_knowledge_baseline", lambda *a, **k: probed.append("baseline"))
    monkeypatch.setattr(kh, "write_recovery_receipt", lambda *a, **k: probed.append("receipt"))

    outcome = write_runtime_manifest_checked("unit-test")

    assert outcome.denied is True
    assert probed == [], f"授权前不得 probe audit / knowledge baseline / receipt: {probed}"


def test_identity_facts_unavailable_is_denial_not_io_failure(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    import llm_loop.runtime.resolver as resolver_mod

    def _boom(*_a, **_k):
        raise RuntimeError("simulated")

    monkeypatch.setattr(resolver_mod, "resolve_effective", _boom)

    outcome = write_runtime_manifest_checked("unit-test")

    assert outcome.denied is True
    assert outcome.failure is None
    assert any(r.startswith("manifest_facts_unavailable") for r in outcome.reasons), outcome.reasons
    assert _tree(root) == []


def test_live_or_unknown_holder_is_denial_not_io_failure(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    rt = root / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    proc = _spawn_live()
    try:
        (rt / "runtime_manifest.json").write_text(
            json.dumps({"service": "unit-test", "pid": proc.pid, "identity_ok": True}),
            encoding="utf-8",
        )
        outcome = write_runtime_manifest_checked("unit-test")
    finally:
        proc.kill()
        proc.wait(timeout=10)

    assert outcome.denied is True
    assert outcome.failure is None
    assert any("live_holder_conflict" in r for r in outcome.reasons), outcome.reasons
    # 拒绝前零副作用：除预置的 runtime/runtime_manifest.json 外不得新增任何文件
    assert _tree(root) == ["runtime", "runtime/runtime_manifest.json"], _tree(root)


def test_authorization_unavailable_is_denial(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)

    def _boom(*_a, **_k):
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(manifest_mod, "authorize_manifest_write", _boom)

    outcome = write_runtime_manifest_checked("unit-test")

    assert outcome.denied is True
    assert any(r.startswith("authorization_unavailable") for r in outcome.reasons), outcome.reasons
    assert _tree(root) == []


def test_write_time_flip_denies_and_skips_recovery_receipt(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    calls: list[str] = []
    monkeypatch.setattr(
        manifest_mod, "write_manifest_checked",
        lambda *_a, **_k: (None, ["live_holder_conflict file=runtime_manifest.json pid=1 state=unknown"]),
    )
    import llm_loop.runtime.audit_health as ah
    import llm_loop.runtime.knowledge_health as kh

    monkeypatch.setattr(ah, "probe_audit_write", lambda *a, **k: calls.append("audit"))
    monkeypatch.setattr(kh, "ensure_knowledge_baseline", lambda *a, **k: calls.append("baseline"))
    monkeypatch.setattr(kh, "write_recovery_receipt", lambda *a, **k: calls.append("receipt"))

    outcome = write_runtime_manifest_checked("unit-test")

    assert outcome.denied is True
    assert outcome.path is None
    assert any("live_holder_conflict" in r for r in outcome.reasons), outcome.reasons
    # V12-C7：授权落盘先于观测/基线——写时翻转时三者一律未发生（不只是 receipt）。
    assert calls == [], f"写时授权翻转前不得 probe audit / baseline / receipt: {calls}"
    assert _tree(root) == [], f"拒绝路径必须零持久写: {_tree(root)}"


# ---------------- F3 纯函数：视图登记 / 未知即拒 / 受管豁免 ----------------


def test_views_register_verified_writers_and_fallbacks(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(root))
    monkeypatch.delenv("LFL_DATA_DIR", raising=False)
    monkeypatch.delenv("LLM_PAYLOAD_TRACE_PATH", raising=False)
    monkeypatch.delenv("LFL_CONTENT_HMAC_KEY_FILE", raising=False)
    monkeypatch.setattr(manifest_mod, "_scheduler_root", lambda _v: root.resolve())

    names = {v["view"]: v for v in writer_root_views()}
    assert {"settings", "lfl_fallback_cwd_data", "lfl_fallback_pkg_root_data",
            "data_dir_env", "scheduler_snapshot"} <= set(names)
    assert "web/routes.py" in names["lfl_fallback_pkg_root_data"]["source"]
    assert "llm/client.py:967" in names["lfl_fallback_cwd_data"]["source"]

    monkeypatch.setenv("LLM_PAYLOAD_TRACE_PATH", str(root / "audit" / "trace.jsonl"))
    traced = {v["view"]: v for v in writer_root_views()}["payload_trace_override"]
    assert traced["containment"] is True
    assert traced["root"] == str((root / "audit").resolve())


def test_unknown_writer_root_is_denial(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("LFL_DATA_DIR", raising=False)
    monkeypatch.setattr(manifest_mod, "_pkg_root_data", lambda: None)
    monkeypatch.setattr(manifest_mod, "_scheduler_root", lambda _v: root.resolve())

    reasons = writer_root_reasons({}, root)
    assert any(r.startswith("writer_root_unknown view=lfl_fallback_pkg_root_data")
               for r in reasons), reasons


def test_managed_bound_split_is_diagnostic_only(monkeypatch, tmp_path):
    root, other = tmp_path / "prod", tmp_path / "other"
    rt = root / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    (rt / "managed_service_deployment.json").write_text(
        json.dumps({"deployment_id": "d1", "generation": 1,
                    "code_root": str(root), "runtime_root": str(root)}),
        encoding="utf-8",
    )
    _isolate(monkeypatch, root, lfl_root=other)
    other.mkdir(parents=True, exist_ok=True)
    bound = {"service": "web", "workspace_root": str(root), "runtime_root": str(root)}

    reasons, diagnostics = writer_root_gate(bound, root)
    assert reasons == [], "受管绑定实例不得被无依据误拦"
    assert diagnostics and all("explicit_migration_required" in d for d in diagnostics)
    assert all("no_silent_rebind" in d for d in diagnostics)

    unbound = {"service": "web", "workspace_root": str(tmp_path / "elsewhere"),
               "runtime_root": str(tmp_path / "elsewhere")}
    reasons2, diagnostics2 = writer_root_gate(unbound, root)
    assert reasons2 and diagnostics2 == []


# ---------------- 兼容：旧调用语义不变 ----------------


def test_legacy_write_runtime_manifest_semantics_unchanged(monkeypatch, tmp_path):
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    path = write_runtime_manifest("unit-test", data_dir=root)
    assert path is not None and Path(path).is_file()

    import llm_loop.runtime.resolver as resolver_mod

    def _boom(*_a, **_k):
        raise RuntimeError("simulated")

    monkeypatch.setattr(resolver_mod, "resolve_effective", _boom)
    assert write_runtime_manifest("unit-test", data_dir=root) is None


def test_b8_entry_contract_two_value_unpack(monkeypatch, tmp_path):
    """B8 web 入口已按 ``path, reasons = _checked("web")`` 接线：必须可 2 值解包。"""
    root = tmp_path / "cand"
    _isolate(monkeypatch, root)
    outcome = write_runtime_manifest_checked("unit-test")
    path, reasons = outcome
    assert isinstance(reasons, (list, tuple))
    assert reasons == ()
    assert path is not None and Path(path).is_file()

    cand2, other2 = tmp_path / "cand2", tmp_path / "other2"
    _isolate(monkeypatch, cand2, lfl_root=other2)
    other2.mkdir(parents=True, exist_ok=True)
    denied = write_runtime_manifest_checked("unit-test")
    path2, reasons2 = denied
    assert path2 is None
    assert isinstance(reasons2, (list, tuple)) and reasons2
    assert denied.denied is True and denied.failure is None
