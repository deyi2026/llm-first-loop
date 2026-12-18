"""The pre-review probe must use the real managed Registry execution boundary."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.core.message import ToolCall, ToolResultStatus
from llm_loop.tools.registry import ToolRegistry
from llm_loop.tools.review_host_admission import HostReviewAdmission, review_preflight_args


def test_preflight_uses_pinned_probe_and_actual_workdir(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    # 注入受控可信 node：本用例只验证「钉住探针 + 真实 workdir」的参数形状，不得依赖
    # 宿主环境恰好存在可信 node。CI runner 上 node 常是组/他人可写，产品按设计必须
    # 拒绝（见 test_preflight_node_rejects_group_writable_binary），此时直接调用会抛
    # trusted_r9_preflight_node_unavailable，而不是返回参数——环境差异被误报成回归。
    monkeypatch.setenv("LFL_RUNTIME_ROOT", str(tmp_path))
    monkeypatch.delenv("LFL_HOME", raising=False)
    monkeypatch.delenv("LFL_R9_PREFLIGHT_NODE_SHA256", raising=False)
    # 不覆盖 PATH：review_preflight_args 还要用 git 解析 workdir 根；受管运行时候选
    # 排在 PATH 候选之前，注入的 node 会被优先采用，无需清空 PATH。
    node = tmp_path / ".tools/node22/bin/node"
    node.parent.mkdir(parents=True)
    node.write_text("#!/bin/sh\n")
    node.chmod(0o755)
    args = review_preflight_args({"action": "start", "kind": "full_test", "workdir": str(root),
                                  "command": "bash scripts/ci_gate.sh"})
    assert args is not None
    assert Path(args["argv"][0]).is_absolute()
    assert Path(args["argv"][0]).name == "node"
    assert args["argv"][1:] == [str(root / "scripts/r9_webui_preflight.mjs"), "--cwd"]
    assert args["workdir"] == str(root) and not args["run_in_background"] and not args["isolation"]
    assert review_preflight_args({"action": "status", "kind": "full_test"}) is None


@pytest.mark.parametrize("installed", [False, True])
def test_deployed_probe_layout_and_hash(tmp_path, monkeypatch, installed):
    import llm_loop.tools.review_host_admission as admission

    root = Path(__file__).resolve().parents[2]
    source = (root / "scripts/r9_webui_preflight.mjs").read_bytes()
    package = tmp_path / ("site-packages/llm_loop" if installed else "src/llm_loop")
    monkeypatch.setattr(admission, "__file__", str(package / "tools/review_host_admission.py"))
    probe = ((package / "_bundled") if installed else tmp_path) / "scripts/r9_webui_preflight.mjs"
    probe.parent.mkdir(parents=True)
    probe.write_bytes(source)
    assert admission._resolve_pinned_preflight_probe() == probe
    probe.write_bytes(b"modified")
    with pytest.raises(ValueError, match="trusted_r9_preflight_probe_unavailable"):
        admission._resolve_pinned_preflight_probe()
    probe.unlink()
    other = tmp_path / "untrusted.mjs"
    other.write_bytes(source)
    probe.symlink_to(other)
    with pytest.raises(ValueError, match="trusted_r9_preflight_probe_unavailable"):
        admission._resolve_pinned_preflight_probe()
    probe.unlink()
    with pytest.raises(ValueError, match="trusted_r9_preflight_probe_unavailable"):
        admission._resolve_pinned_preflight_probe()


def test_preflight_node_managed_runtime_and_absolute_path(tmp_path, monkeypatch):
    import llm_loop.tools.review_host_admission as admission

    monkeypatch.setenv("LFL_RUNTIME_ROOT", str(tmp_path))
    monkeypatch.delenv("LFL_HOME", raising=False)
    monkeypatch.setenv("PATH", "relative-bin:")
    node = tmp_path / ".tools/node22/bin/node"
    node.parent.mkdir(parents=True)
    node.write_text("#!/bin/sh\n")
    node.chmod(0o755)
    assert admission._resolve_preflight_node() == str(node)
    node.unlink()
    with pytest.raises(ValueError, match="trusted_r9_preflight_node_unavailable"):
        admission._resolve_preflight_node()
    monkeypatch.setenv("PATH", str(node.parent))
    node.write_text("#!/bin/sh\n")
    node.chmod(0o755)
    monkeypatch.delenv("LFL_RUNTIME_ROOT")
    assert admission._resolve_preflight_node() == str(node)


def test_authority_without_probe_capability_is_blocked_fail_closed():
    """注入对象没有 preflight_args：不得跳过探测直接放行 reviewer。"""
    registry = ToolRegistry()
    registry.set_review_admission(object())
    call = ToolCall(id="review", name="review_admission", arguments={"action": "start"})
    denied = registry._review_environment_precheck(call)
    assert denied is not None and denied.status == ToolResultStatus.BLOCKED
    assert "reviewer not started" in denied.content


def test_probe_capability_only_gates_calls_that_need_the_probe():
    """[应拦/应放实测] 缺失能力只拦 start/resume 的探针型 kind（P2-2）。

    记录型动作（status/history）与非探针 kind（article_publish）既不启动
    reviewer 也不跑探针：能力缺失不得把它们一并 BLOCKED，否则登记/查看入口
    被误锁在 R9_WEBUI_ENV_UNAVAILABLE 上。
    """
    registry = ToolRegistry()
    registry.set_review_admission(object())
    for arguments in (
        {"action": "status"},
        {"action": "history"},
        {"action": "status", "kind": "full_test"},
        {"action": "start", "kind": "article_publish"},
        {"action": "resume", "kind": "article_publish"},
    ):
        call = ToolCall(id="review-skip", name="review_admission", arguments=arguments)
        assert registry._review_environment_precheck(call) is None, arguments
    for arguments in (
        {"action": "start", "kind": "full_test"},
        {"action": "start", "kind": "git_push"},
        {"action": "resume", "kind": "full_test"},
        {"action": "resume", "kind": "git_push"},
    ):
        call = ToolCall(id="review-block", name="review_admission", arguments=arguments)
        denied = registry._review_environment_precheck(call)
        assert denied is not None and denied.status == ToolResultStatus.BLOCKED, arguments


def test_registry_probe_scope_mirrors_selector_scope():
    """registry 的镜像门槛不得与选择器漂移（漂移=探针被静默跳过）。"""
    import llm_loop.tools.registry as registry_module
    import llm_loop.tools.review_host_admission as admission

    assert registry_module._R9_PROBE_ACTIONS == admission.PREFLIGHT_PROBE_ACTIONS
    assert registry_module._R9_PROBE_KINDS == admission.PREFLIGHT_PROBE_KINDS


def test_registry_preflight_dispatch_and_fail_closed(monkeypatch):
    import llm_loop.tools.review_host_admission as admission
    registry = ToolRegistry()
    registry.set_review_admission(HostReviewAdmission())
    args = {"argv": ["node", "/trusted/probe.mjs", "--cwd"], "workdir": "/candidate",
            "run_in_background": False, "isolation": False}
    monkeypatch.setattr(admission, "review_preflight_args", lambda _: args)
    calls = []
    status = ToolResultStatus.FAILURE
    content = "EPERM"
    def execute(call):
        calls.append(call)
        return SimpleNamespace(status=status, content=content)
    monkeypatch.setattr(registry, "execute", execute)
    call = ToolCall(id="review", name="review_admission", arguments={"action": "start"})
    denied = registry._review_environment_precheck(call)
    assert denied is not None and denied.status == ToolResultStatus.BLOCKED
    assert "reviewer not started" in denied.content
    assert calls[0].name == "execute_command" and calls[0].arguments == args
    status = ToolResultStatus.SUCCESS
    assert registry._review_environment_precheck(call) is not None  # missing actual probe marker
    content = "[R9_WEBUI_PREFLIGHT_OK]"
    assert registry._review_environment_precheck(call) is None


def test_real_registry_blocks_review_dispatch_until_probe_passes(monkeypatch):
    import llm_loop.tools.review_host_admission as admission
    from llm_loop.core.message import ToolResult
    from llm_loop.tools.review_host_admission import HostReviewAdmission

    registry = ToolRegistry()
    registry.set_review_admission(HostReviewAdmission())
    args = {"argv": ["node", "/trusted/probe.mjs", "--cwd"], "workdir": "/candidate",
            "run_in_background": False, "isolation": False}
    monkeypatch.setattr(admission, "review_preflight_args", lambda _: args)
    calls = []
    success = False
    def probe(**kwargs):
        calls.append("probe")
        return ToolResult(ToolResultStatus.SUCCESS if success else ToolResultStatus.FAILURE,
                          "[R9_WEBUI_PREFLIGHT_OK]" if success else "EPERM", "", "execute_command")
    def review(**kwargs):
        calls.append("review")
        return ToolResult(ToolResultStatus.SUCCESS, "review launched", "", "review_admission")
    registry._tools["execute_command"] = SimpleNamespace(name="execute_command", execute=probe)
    registry._tools["review_admission"] = SimpleNamespace(name="review_admission", execute=review)
    call = ToolCall(id="review-real", name="review_admission", arguments={"action": "start"})
    denied = registry.execute(call)
    assert denied.status == ToolResultStatus.BLOCKED and calls == ["probe"], denied.content
    success = True
    accepted = registry.execute(call)
    assert accepted.status == ToolResultStatus.SUCCESS and calls == ["probe", "probe", "review"], accepted.content


# --- R5.2（2026-12-04 设计 v1.2 §3.5）：R9 preflight node 可信根 ---------------
def _r52_isolate_env(monkeypatch) -> None:
    monkeypatch.delenv("LFL_RUNTIME_ROOT", raising=False)
    monkeypatch.delenv("LFL_HOME", raising=False)
    monkeypatch.delenv("LFL_R9_PREFLIGHT_NODE_SHA256", raising=False)


def test_preflight_node_rejects_world_writable_ancestor(tmp_path, monkeypatch):
    """PATH 中他人可写（无 sticky）目录里的 node → 拒绝（应拦输入）。"""
    import llm_loop.tools.review_host_admission as admission

    _r52_isolate_env(monkeypatch)
    directory = tmp_path / "ww"
    directory.mkdir()
    directory.chmod(0o777)
    node = directory / "node"
    node.write_text("#!/bin/sh\n")
    node.chmod(0o755)
    monkeypatch.setenv("PATH", str(directory))
    with pytest.raises(ValueError, match="ancestor_world_writable"):
        admission._resolve_preflight_node()


def test_preflight_node_rejects_group_writable_binary(tmp_path, monkeypatch):
    """node 文件本身组/他人可写 → 拒绝（可被同组进程替换）。"""
    import llm_loop.tools.review_host_admission as admission

    _r52_isolate_env(monkeypatch)
    directory = tmp_path / "bin"
    directory.mkdir()
    directory.chmod(0o700)
    node = directory / "node"
    node.write_text("#!/bin/sh\n")
    node.chmod(0o775)
    monkeypatch.setenv("PATH", str(directory))
    with pytest.raises(ValueError, match="file_group_or_other_writable"):
        admission._resolve_preflight_node()


def test_preflight_node_digest_pin(tmp_path, monkeypatch):
    """Host 钉住摘要时：被替换的 node（非钉住摘要）拒绝，逐字节匹配则通过。"""
    import llm_loop.tools.review_host_admission as admission

    _r52_isolate_env(monkeypatch)
    directory = tmp_path / "bin"
    directory.mkdir()
    directory.chmod(0o700)
    node = directory / "node"
    node.write_text("#!/bin/sh\n")
    node.chmod(0o755)
    monkeypatch.setenv("PATH", str(directory))
    monkeypatch.setenv("LFL_R9_PREFLIGHT_NODE_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="digest_mismatch"):
        admission._resolve_preflight_node()
    monkeypatch.setenv("LFL_R9_PREFLIGHT_NODE_SHA256",
                       admission._digest(node.read_bytes()))
    assert admission._resolve_preflight_node() == str(node.resolve())
