"""err1210 P0 恢复回归测试（.codeartsdoer/specs/err1210_locating，tasks 1.3/2.4/3.7/5.x）.

覆盖:
- T1.3 payload_trace 按日轮转 + 过期清理 + 无代码读取方固化
- T2.4 三函数边界（parse_provider_error_code / reset_hotcard_consumed / restore_gate_note）
- exact 1210 classification + bounded tail-user wire normalization
- no-transform zero retry / changed-payload one retry / per-run exhaustion

零真实网络（_FakeLLMClient 可编程异常队列）。
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest

from llm_loop.core.cache_health import CacheHealthMonitor
from llm_loop.core.loop.engine_services.recovery_controller import RecoveryController
from llm_loop.core.loop.err1210 import is_err1210, snapshot_offending_payload
from llm_loop.core.loop.hotcard import (
    hotcard_path,
    pop_hotcard,
    reset_hotcard_consumed,
    write_hotcard,
)
from llm_loop.llm.client import _cleanup_trace_shards, _maybe_rotate_trace_file
from llm_loop.llm.errors import LLMHTTPError, parse_provider_error_code

from .test_model_attribution import (
    _FakeLLMClient,
    _make_engine,
    _make_pool,
    _settings,
)

_ERR1210_BODY = '{"error":{"code":"1210","message":"Invalid parameter"}}'


def _e1210() -> LLMHTTPError:
    return LLMHTTPError("400 Invalid parameter", status_code=400, body=_ERR1210_BODY)


# ── payload_trace 读取方固化守卫（精确语义判定，非文件名/子串放行） ──
#
# 事实边界（本守卫不是安全保证）：只钉住"src/ 内不得出现 payload_trace 的代码读取方"
# 这一回归事实，防止未来新增读取方忽略跨分片聚合；它不证明写入侧行为正确，也不替代
# 对读取方的人工审查。
#
# 允许的引用只有三类，且都必须按**精确模块 + AST 形状**判定：
#   ① ``src/llm_loop/llm/client.py`` 的写入侧本体（该语句内不得出现读取调用）；
#   ② 任意文件的注释性提及（既有边界：注释不构成读取方）；
#   ③ ``src/llm_loop/runtime/manifest.py`` 中唯一一处**声明式 writer-root 视图登记**
#      ``_add("payload_trace_override", <根表达式>, "<来源>", containment=True)``
#      —— 它登记"写入方根"供隔离实例判定，不是读取 payload_trace。
# 扫描面失效（git 不可用 / 退出码非 0-1 / 零命中）一律 fail-closed，不得静默通过。

_PAYLOAD_TRACE = "payload_trace"
_CLIENT_WRITER = "src/llm_loop/llm/client.py"
_MANIFEST_MODULE = "src/llm_loop/runtime/manifest.py"
_DECLARATIVE_VIEW = "payload_trace_override"
_READ_CALL_ATTRS = frozenset({"read", "read_text", "read_bytes", "readline", "readlines"})


def _git_grep_payload_trace(root: Path) -> list[tuple[str, int, str]]:
    """枚举 tracked ``src/`` 内的 payload_trace 引用；扫描失败必须抛错（fail-closed）。"""
    r = subprocess.run(
        ["git", "-C", str(root), "grep", "-n", _PAYLOAD_TRACE, "--", "src/"],
        capture_output=True,
        text=True,
    )
    if r.returncode not in (0, 1):
        raise AssertionError(
            f"payload_trace 扫描失败（fail-closed）: rc={r.returncode} stderr={r.stderr[:300]}"
        )
    hits: list[tuple[str, int, str]] = []
    for line in r.stdout.splitlines():
        if _PAYLOAD_TRACE not in line:
            continue
        path, lineno, content = line.split(":", 2)
        hits.append((path, int(lineno), content))
    if not hits:
        raise AssertionError(
            "payload_trace 扫描零命中：扫描面失效（fail-closed），不得静默通过"
        )
    return hits


def _covering_stmt(tree: ast.AST, lineno: int) -> ast.stmt | None:
    """覆盖该行的最内层语句节点（用于精确判定引用所处的调用形状）。"""
    best: ast.stmt | None = None
    best_span = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        if node.lineno <= lineno <= end:
            span = end - node.lineno
            if best is None or span < best_span:
                best, best_span = node, span
    return best


def _has_read_call(node: ast.AST) -> bool:
    """结构化读取判定：读取方法调用，或以读模式打开文件。"""
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Call):
            continue
        func = sub.func
        if isinstance(func, ast.Attribute) and func.attr in _READ_CALL_ATTRS:
            return True
        if isinstance(func, ast.Name) and func.id == "open":
            mode = None
            if len(sub.args) >= 2 and isinstance(sub.args[1], ast.Constant):
                mode = sub.args[1].value
            for kw in sub.keywords:
                if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                    mode = kw.value.value
            if isinstance(mode, str) and "r" in mode:
                return True
    return False


def _payload_trace_refs(node: ast.AST) -> list[ast.AST]:
    """子树内所有 payload_trace 代码引用（字符串字面量 / 名字 / 属性）。"""
    refs: list[ast.AST] = []
    for sub in ast.walk(node):
        if ((isinstance(sub, ast.Constant) and isinstance(sub.value, str)
             and _PAYLOAD_TRACE in sub.value)
                or (isinstance(sub, ast.Name) and _PAYLOAD_TRACE in sub.id)
                or (isinstance(sub, ast.Attribute) and _PAYLOAD_TRACE in sub.attr)):
            refs.append(sub)
    return refs


def _is_declarative_writer_root_registration(tree: ast.AST, lineno: int) -> bool:
    """manifest.py 中唯一允许的 payload_trace 代码引用：writer-root 视图登记调用。

    精确形状：``_add("payload_trace_override", <根表达式>, "<来源>", containment=True)``
    —— 首参必须是固定 view 名字面量、第三个位置参数必须是字符串字面量（来源标注）、
    必须带 ``containment=True`` 关键字、该调用必须真的覆盖命中行；且所在语句内
    不得出现任何其它 payload_trace 引用、不得出现读取调用（改成读调用即拒绝）。
    """
    stmt = _covering_stmt(tree, lineno)
    if stmt is None:
        return False
    for node in ast.walk(stmt):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Name) and func.id == "_add"):
            continue
        if not node.args or not isinstance(node.args[0], ast.Constant):
            continue
        if node.args[0].value != _DECLARATIVE_VIEW:
            continue
        if len(node.args) < 3 or not isinstance(node.args[2], ast.Constant) \
                or not isinstance(node.args[2].value, str):
            continue
        if not any(kw.arg == "containment" and isinstance(kw.value, ast.Constant)
                   and kw.value.value is True for kw in node.keywords):
            continue
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        if not (node.lineno <= lineno <= end):
            continue
        if _has_read_call(stmt):
            return False
        refs = _payload_trace_refs(stmt)
        return len(refs) == 1 and refs[0] is node.args[0]
    return False


def _payload_trace_violations(root: Path, hits: list[tuple[str, int, str]]) -> list[str]:
    """把命中行按精确语义分类，返回违规说明（空 = 无读取方）。"""
    trees: dict[str, ast.AST] = {}
    violations: list[str] = []
    for path, lineno, content in hits:
        if content.lstrip().startswith("#"):
            continue  # 注释性提及：既有边界保留
        if "read" in content.lower():
            violations.append(f"{path}:{lineno}: 含 read 字样（疑似读取方） {content.strip()}")
            continue
        if path not in trees:
            trees[path] = ast.parse((root / path).read_text(encoding="utf-8"))
        tree = trees[path]
        stmt = _covering_stmt(tree, lineno)
        if path == _CLIENT_WRITER:
            if stmt is not None and _has_read_call(stmt):
                violations.append(
                    f"{path}:{lineno}: 写入侧出现读取调用 {content.strip()}"
                )
            continue
        if path == _MANIFEST_MODULE and _is_declarative_writer_root_registration(tree, lineno):
            continue
        violations.append(
            f"{path}:{lineno}: 写入侧/声明式 writer-root 登记之外的引用 {content.strip()}"
        )
    return violations


def _scan_payload_trace(root: Path) -> list[str]:
    return _payload_trace_violations(root, _git_grep_payload_trace(root))


def _make_src_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    """最小 tracked 仓库（git init + add，不提交），供负例使用。"""
    root = tmp_path / "repo"
    root.mkdir()
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    return root


# ── T1.3: payload_trace 轮转 ──


class TestTraceRotation:
    def test_rotate_on_cross_day_mtime(self, tmp_path, monkeypatch):
        active = tmp_path / "payload_trace.jsonl"
        active.write_text('{"a":1}\n', encoding="utf-8")
        # 伪造昨日 mtime
        old = time.time() - 86400 * 2
        os.utime(active, (old, old))
        import llm_loop.llm.client as client_mod

        monkeypatch.setattr(client_mod, "_TRACE_ROTATE_LAST_CHECK", 0.0)
        out = _maybe_rotate_trace_file(str(active))
        assert out == str(active)
        shards = list(tmp_path.glob("payload_trace-*.jsonl"))
        assert len(shards) == 1
        assert not active.exists() or active.read_text() == ""  # 活跃文件已切走

    def test_no_rotate_same_day(self, tmp_path, monkeypatch):
        active = tmp_path / "payload_trace.jsonl"
        active.write_text('{"a":1}\n', encoding="utf-8")
        import llm_loop.llm.client as client_mod

        monkeypatch.setattr(client_mod, "_TRACE_ROTATE_LAST_CHECK", 0.0)
        _maybe_rotate_trace_file(str(active))
        assert active.exists()
        assert not list(tmp_path.glob("payload_trace-*.jsonl"))

    def test_throttled_within_hour(self, tmp_path, monkeypatch):
        active = tmp_path / "payload_trace.jsonl"
        active.write_text('{"a":1}\n', encoding="utf-8")
        old = time.time() - 86400 * 2
        os.utime(active, (old, old))
        import llm_loop.llm.client as client_mod

        monkeypatch.setattr(client_mod, "_TRACE_ROTATE_LAST_CHECK", time.time() - 60)
        _maybe_rotate_trace_file(str(active))
        assert active.exists()  # 节流期内不实际检查

    def test_cleanup_expired_shards(self, tmp_path, monkeypatch):
        active = tmp_path / "payload_trace.jsonl"
        active.write_text("{}", encoding="utf-8")
        stale = tmp_path / "payload_trace-20200101.jsonl"
        stale.write_text("{}", encoding="utf-8")
        old = time.time() - 86400 * 30  # 清理按 mtime 判定（文件名仅命名约定）
        os.utime(stale, (old, old))
        fresh = tmp_path / "payload_trace-20990101.jsonl"
        fresh.write_text("{}", encoding="utf-8")
        monkeypatch.setenv("LLM_PAYLOAD_TRACE_RETAIN_DAYS", "7")
        _cleanup_trace_shards(active)
        assert not stale.exists()
        assert fresh.exists()

    def test_no_code_reader_regression(self):
        """固化'全仓无 payload_trace 代码读取方'事实（防未来新增读取方忽略跨分片聚合）.

        判定按精确模块 + AST 形状（见上方守卫说明）：client.py 写入侧本体、注释性提及、
        manifest.py 的声明式 writer-root 视图登记三类之外的一切引用都算违规；
        扫描失败或零命中一律 fail-closed，不得静默通过。
        """
        root = Path(__file__).resolve().parents[2]
        violations = _scan_payload_trace(root)
        assert not violations, "payload_trace 出现了写入侧之外的引用:\n" + "\n".join(violations)

    def test_wildcard_aggregation(self, tmp_path, monkeypatch):
        """轮转后 payload_trace*.jsonl 通配聚合可覆盖活跃+历史分片（离线消费习惯）."""
        monkeypatch.chdir(tmp_path)
        (tmp_path / "payload_trace.jsonl").write_text('{"i":1}\n', encoding="utf-8")
        (tmp_path / "payload_trace-20200101.jsonl").write_text('{"i":0}\n', encoding="utf-8")
        rows = []
        for p in sorted(tmp_path.glob("payload_trace*.jsonl")):
            rows.extend(json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip())
        assert [r["i"] for r in rows] == [0, 1]


class TestPayloadTraceReaderGuard:
    """守卫边界契约：允许面必须靠精确形状命中，其余一律拒绝（含扫描失败）。"""

    def test_manifest_real_read_is_violation(self, tmp_path):
        root = _make_src_repo(tmp_path, {
            "src/llm_loop/runtime/manifest.py": (
                "def load(root):\n"
                "    return (root / \"payload_trace.jsonl\").read_text()\n"
            ),
        })
        violations = _scan_payload_trace(root)
        assert violations, violations
        assert any("manifest.py" in v for v in violations), violations

    def test_other_module_reference_is_violation(self, tmp_path):
        root = _make_src_repo(tmp_path, {
            "src/llm_loop/other/mod.py": "TRACE = \"payload_trace.jsonl\"\n",
        })
        assert _scan_payload_trace(root)

    def test_manifest_extra_reference_is_violation(self, tmp_path):
        root = _make_src_repo(tmp_path, {
            "src/llm_loop/runtime/manifest.py": (
                "_TRACE_FILE = \"payload_trace.jsonl\"\n"
                "def views(trace):\n"
                "    _add(\"payload_trace_override\", trace.parent,\n"
                "         \"llm/client.py:964\", containment=True)\n"
            ),
        })
        violations = _scan_payload_trace(root)
        assert any("payload_trace.jsonl" in v for v in violations), violations

    def test_registration_turned_into_read_call_is_violation(self, tmp_path):
        root = _make_src_repo(tmp_path, {
            "src/llm_loop/runtime/manifest.py": (
                "def views(trace):\n"
                "    _add(\"payload_trace_override\", open(trace, \"rb\"),\n"
                "         \"llm/client.py:964\", containment=True)\n"
            ),
        })
        assert _scan_payload_trace(root)

    def test_client_read_call_is_violation(self, tmp_path):
        root = _make_src_repo(tmp_path, {
            "src/llm_loop/llm/client.py": (
                "def load():\n"
                "    with open(\"payload_trace.jsonl\", \"rb\") as fh:\n"
                "        return fh\n"
            ),
        })
        assert _scan_payload_trace(root)

    def test_scan_failure_fails_closed(self, tmp_path, monkeypatch):
        class _R:
            returncode = 128
            stdout = ""
            stderr = "fatal: not a git repository"

        monkeypatch.setattr(subprocess, "run", lambda *a, **k: _R())
        with pytest.raises(AssertionError):
            _git_grep_payload_trace(tmp_path)

    def test_zero_hit_scan_fails_closed(self, tmp_path):
        root = _make_src_repo(tmp_path, {"src/llm_loop/llm/client.py": "x = 1\n"})
        with pytest.raises(AssertionError):
            _scan_payload_trace(root)

    def test_shape_based_allowance(self, tmp_path):
        root = _make_src_repo(tmp_path, {
            "src/llm_loop/llm/client.py": (
                "def write(path):\n"
                "    with open(path, \"a\") as fh:\n"
                "        fh.write(\"payload_trace\")\n"
            ),
            "src/llm_loop/runtime/manifest.py": (
                "def views(trace):\n"
                "    _add(\"payload_trace_override\", trace.parent,\n"
                "         \"llm/client.py:964\", containment=True)\n"
            ),
            "src/llm_loop/core/loop/note.py": "# payload_trace 关联键说明\n",
        })
        assert _scan_payload_trace(root) == []


# ── T2.4: 三函数边界 ──


class TestParseProviderErrorCode:
    def test_plain_json(self):
        assert parse_provider_error_code(_ERR1210_BODY) == "1210"

    def test_escaped_json_string(self):
        body = json.dumps(_ERR1210_BODY)  # '"{\\"error\\":{...}}"'
        assert parse_provider_error_code(body) == "1210"

    def test_double_escaped(self):
        body = json.dumps(json.dumps(_ERR1210_BODY))
        assert parse_provider_error_code(body) == "1210"

    def test_prefix_suffix_noise(self):
        body = f"upstream said: {_ERR1210_BODY} (truncated)"
        assert parse_provider_error_code(body) == "1210"

    def test_empty_and_garbage(self):
        assert parse_provider_error_code("") is None
        assert parse_provider_error_code("not json at all") is None
        assert parse_provider_error_code('{"error":{"code":"abc"}}') == "abc"
        assert parse_provider_error_code('{"other":1}') is None


class TestResetHotcardConsumed:
    def test_reset_and_repop(self, tmp_path):
        write_hotcard(origin_session="other-sess", anchor="任务A", data_dir=tmp_path)
        text = pop_hotcard(session_id="sess-1", data_dir=tmp_path, authorized=True)
        # R3 pointer contract: old action prose stays in the durable card, explicit view is 2-line pointer.
        assert text and "anchor=1" in text and "ref=file:" in text
        assert "任务A" not in text
        card = json.loads(hotcard_path(tmp_path).read_text(encoding="utf-8"))
        assert card["consumed"] is True
        # 默认 reset 无授权 → 不得复活。
        assert reset_hotcard_consumed(session_id="sess-1", data_dir=tmp_path) is False
        assert reset_hotcard_consumed(
            session_id="sess-1", data_dir=tmp_path, authorized=True
        ) is True
        card = json.loads(hotcard_path(tmp_path).read_text(encoding="utf-8"))
        assert card["consumed"] is False and card["consumed_by"] == ""
        # 复位后仍需再次显式授权才能 pop；build 不会调用此路径。
        again = pop_hotcard(session_id="sess-1", data_dir=tmp_path, authorized=True)
        assert again == text

    def test_stale_card_not_reset(self, tmp_path):
        write_hotcard(origin_session="other-sess", anchor="任务A", data_dir=tmp_path)
        pop_hotcard(session_id="sess-1", data_dir=tmp_path, authorized=True)
        # 不同会话请求复位 → 拒绝（防复活已被新事件接管的卡）
        assert reset_hotcard_consumed(
            session_id="sess-2", data_dir=tmp_path, authorized=True
        ) is False

    def test_missing_card_returns_false(self, tmp_path):
        assert reset_hotcard_consumed(session_id="s", data_dir=tmp_path) is False

    def test_idempotent_double_reset(self, tmp_path):
        write_hotcard(origin_session="o", anchor="a", data_dir=tmp_path)
        pop_hotcard(session_id="s1", data_dir=tmp_path, authorized=True)
        assert reset_hotcard_consumed(
            session_id="s1", data_dir=tmp_path, authorized=True
        ) is True
        assert reset_hotcard_consumed(
            session_id="s1", data_dir=tmp_path, authorized=True
        ) is False  # 已复位


class TestRestoreGateNote:
    def test_restore_then_take(self):
        mon = CacheHealthMonitor()
        sid = "sess-x"
        assert mon.take_gate_note(sid) is False  # 无标记
        mon.restore_gate_note(sid)  # 对不存在桶 fail-open 置位
        assert mon.take_gate_note(sid) is True
        assert mon.take_gate_note(sid) is False  # 一次性


# ── T3.7: 模块级 ──


class TestIsErr1210:
    def test_positive(self):
        assert is_err1210(_e1210()) is True

    def test_negative_status(self):
        e = LLMHTTPError("x", status_code=500, body=_ERR1210_BODY)
        assert is_err1210(e) is False

    def test_negative_code(self):
        e = LLMHTTPError("x", status_code=400, body='{"error":{"code":"1211"}}')
        assert is_err1210(e) is False

    def test_negative_unparseable(self):
        e = LLMHTTPError("x", status_code=400, body="")
        assert is_err1210(e) is False



class TestTailUserNormalization:
    def test_lossless_tail_merge_changes_only_wire_shape(self):
        ctl = RecoveryController(object())  # helper does not consume host
        msgs = [
            {"role": "system", "content": "S"},
            {"role": "assistant", "content": "A"},
            {"role": "user", "content": "U1"},
            {"role": "user", "content": "U2"},
            {"role": "user", "content": "U3"},
        ]
        out = ctl._aggregate_tail_users(msgs)
        assert out is not None
        assert out[:2] == msgs[:2]
        assert len(out) == 3
        assert out[-1]["role"] == "user"
        assert out[-1]["content"].split(ctl._AGG_SEPARATOR) == ["U1", "U2", "U3"]
        assert msgs[-1]["content"] == "U3"  # copy-on-write

    def test_single_tail_user_needs_no_transform(self):
        ctl = RecoveryController(object())
        assert ctl._aggregate_tail_users([{"role": "user", "content": "U"}]) is None

    def test_non_string_or_over_bound_fails_open(self):
        ctl = RecoveryController(object())
        assert ctl._aggregate_tail_users([
            {"role": "user", "content": "a"}, {"role": "user", "content": {"x": 1}}
        ]) is None
        assert ctl._aggregate_tail_users([
            {"role": "user", "content": str(i)} for i in range(17)
        ]) is None


_PROVIDER_JSON = json.dumps(
    {
        "zhipu": {
            "base_url": "https://api.zhipu.local/v1",
            "api_key_env": "ZHIPU_API_KEY",
            "models": {"glm-5": {"context": 300000, "thinking": True, "cost_tier": "low"}},
            "default_model": "glm-5",
        },
    }
)


def _mk(tmp_path, monkeypatch, *, responses):
    monkeypatch.setenv("ZHIPU_API_KEY", "k")
    settings = _settings(
        tmp_path,
        model_providers_raw=_PROVIDER_JSON,
        llm_model="zhipu/glm-5",
        history_max_chars=300_000,
    )
    fake = _FakeLLMClient("zhipu/glm-5")
    fake.queue(responses)
    pool = _make_pool(settings, fake, cached={"zhipu": fake})
    engine = _make_engine(tmp_path, pool, settings)
    return engine, fake


def _resp(content="恢复后的正常回答"):
    from llm_loop.llm.client import LLMResponse
    return LLMResponse(content=content, tool_calls=[], provider="fake")


class TestMechanicalRecovery:
    def test_modern_single_user_1210_does_not_blind_retry(self, tmp_path, monkeypatch):
        engine, fake = _mk(tmp_path, monkeypatch, responses=[_e1210()])
        sid = engine.session.create()
        result = engine.run(sid, "真实用户任务")
        assert "LLM 调用异常" in result.final_answer
        assert len(fake.calls) == 1
        assert not any(a.get("action_type") == "aggregate_retry" for a in engine.status.snapshot().get("action_trace", []))

    def test_changed_payload_retries_once_and_recovers(self, tmp_path, monkeypatch):
        engine, fake = _mk(tmp_path, monkeypatch, responses=[_resp("聚合后成功")])
        sid = engine.session.create()
        engine._recovery._err1210_run_begin()
        sess = engine.session.load(sid)
        messages = [
            {"role": "system", "content": "S"},
            {"role": "user", "content": "U1"},
            {"role": "user", "content": "U2"},
        ]
        out = engine._recovery._try_err1210_recovery(
            exc=_e1210(), sess=sess, messages=messages, tools_param=[], llm_client=fake,
            chat_model_arg=None, timeout_s=10.0, session_id=sid, model_label="zhipu/glm-5",
        )
        assert out.recovered is True
        assert out.provider_retry_count == 1
        assert out.transformed_tail_users == 2
        assert len(fake.calls) == 1
        assert len(fake.calls[0]["messages"]) == 2
        assert fake.calls[0]["messages"][-1]["content"].split(engine._recovery._AGG_SEPARATOR) == ["U1", "U2"]

    def test_changed_payload_still_1210_exhausts_after_one_retry(self, tmp_path, monkeypatch):
        engine, fake = _mk(tmp_path, monkeypatch, responses=[_e1210()])
        sid = engine.session.create()
        engine._recovery._err1210_run_begin()
        sess = engine.session.load(sid)
        out = engine._recovery._try_err1210_recovery(
            exc=_e1210(), sess=sess,
            messages=[{"role":"user","content":"a"},{"role":"user","content":"b"}],
            tools_param=[], llm_client=fake, chat_model_arg=None, timeout_s=10.0,
            session_id=sid, model_label="zhipu/glm-5",
        )
        assert out.recovered is False and out.exhausted is True
        assert out.provider_retry_count == 1
        assert len(fake.calls) == 1

    def test_recovery_disabled_makes_zero_provider_calls(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ERR1210_RECOVERY", "0")
        engine, fake = _mk(tmp_path, monkeypatch, responses=[])
        sid = engine.session.create()
        engine._recovery._err1210_run_begin()
        out = engine._recovery._try_err1210_recovery(
            exc=_e1210(), sess=engine.session.load(sid),
            messages=[{"role":"user","content":"a"},{"role":"user","content":"b"}],
            tools_param=[], llm_client=fake, chat_model_arg=None, timeout_s=10.0,
            session_id=sid,
        )
        assert out.attempted is False and out.provider_retry_count == 0
        assert fake.calls == []

    def test_same_run_second_recovery_is_blocked_mechanically(self, tmp_path, monkeypatch):
        engine, fake = _mk(tmp_path, monkeypatch, responses=[_resp("first")])
        sid = engine.session.create()
        engine._recovery._err1210_run_begin()
        kwargs = dict(
            exc=_e1210(), sess=engine.session.load(sid),
            messages=[{"role":"user","content":"a"},{"role":"user","content":"b"}],
            tools_param=[], llm_client=fake, chat_model_arg=None, timeout_s=10.0,
            session_id=sid,
        )
        first = engine._recovery._try_err1210_recovery(**kwargs)
        second = engine._recovery._try_err1210_recovery(**kwargs)
        assert first.recovered is True
        assert second.attempted is True and second.exhausted is True and second.provider_retry_count == 0
        assert len(fake.calls) == 1


def test_snapshot_is_diagnostic_only_without_injection_span(tmp_path, monkeypatch):
    monkeypatch.setenv("ERR1210_SNAPSHOT", "1")
    p = snapshot_offending_payload(
        messages=[{"role":"user","content":"x"}], tools=[], params={"round_no": 1},
        session_id="s12345678", model="zhipu/glm-5", data_dir=tmp_path,
    )
    assert p is not None
    row = json.loads(p.read_text(encoding="utf-8"))
    assert row["schema"] == 3
    assert row["recovery_contract"] == "tail_user_normalization_only"
    assert "ts_local" in row and "ts_utc" not in row
    local_ts = datetime.fromisoformat(row["ts_local"])
    assert local_ts.tzinfo is not None
    assert local_ts.utcoffset() == datetime.now().astimezone().utcoffset()
    assert "injection_span" not in row


def test_retired_recovery_control_plane_absent():
    import llm_loop.core.loop.err1210 as err
    from llm_loop.core.loop.engine_services.recovery_controller import RecoveryController

    for name in ("_strip_tail_injections", "_defer_store", "_note_defer_replayed", "_err1210_try_runtime_retry"):
        assert not hasattr(RecoveryController, name)
    for name in ("InjectedEntry", "InjectionSpan", "SlotKind", "record_defer_event", "content_prefix_sha"):
        assert not hasattr(err, name)
