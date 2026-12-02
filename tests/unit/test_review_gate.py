"""EVO-20261014-7ba73d88: push/publish/全量测试 review gate 闸提示。

锁定：前置审查义务、观测提示不冒充真实回执、事件如实标未核验；
观测异常不构成免审。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from llm_loop.tools.review_gate import (
    classify_review_gate_command,
    make_review_gate_probe,
    review_gate_note,
)


def test_gate_triggers_on_git_push_variants() -> None:
    assert classify_review_gate_command("git push") == "git_push"
    assert classify_review_gate_command("git push origin main") == "git_push"
    assert (
        classify_review_gate_command("git push --force-with-lease origin t")
        == "git_push"
    )
    assert classify_review_gate_command("/usr/bin/git push origin main") == "git_push"
    assert classify_review_gate_command("git -C repo push origin main") == "git_push"
    assert classify_review_gate_command("cd repo && git push origin main") == "git_push"


def test_gate_triggers_on_full_pytest_only() -> None:
    assert classify_review_gate_command("pytest") == "full_test"
    assert classify_review_gate_command("python -m pytest -q") == "full_test"
    assert classify_review_gate_command(".venv/bin/python -m pytest") == "full_test"
    # 收窄后不触发（子集不算全量闸面）。
    assert classify_review_gate_command("pytest tests/unit/test_a.py") is None
    assert classify_review_gate_command("pytest -k fence") is None
    assert classify_review_gate_command("pytest src/x.py::test_y") is None
    assert classify_review_gate_command("pytest -m slow") is None


def test_gate_ignores_pytest_non_execution_forms() -> None:
    """EVO-20261125-86a9864e：pytest 非执行形态不是全量测试闸面.

    2026-11-25 16:05 实测：`python3 -m pytest --version` 与只读探测串联时，观测行
    把它归为「动作=全量 pytest」。修复后仅当文本内全部 pytest 调用都是非执行形态
    才不归类；同串只要有一处真实调用，仍是全量闸面。
    """
    assert classify_review_gate_command("python3 -m pytest --version") is None
    assert classify_review_gate_command("pytest --version") is None
    assert classify_review_gate_command("pytest -V") is None
    assert classify_review_gate_command("python3 -m pytest --co") is None
    assert classify_review_gate_command("pytest --collect-only") is None
    assert classify_review_gate_command("pytest -h") is None
    assert classify_review_gate_command("pytest --help") is None
    assert (
        classify_review_gate_command(
            'grep -n "pythonpath" pyproject.toml; echo ---PY---; python3 --version; '
            "python3 -m pytest --version; echo ---WHICH---"
        )
        is None
    )
    # 应拦仍拦：同串含真实 pytest 调用。
    assert classify_review_gate_command("pytest --version; pytest") == "full_test"
    assert classify_review_gate_command("pytest -q; pytest --version") == "full_test"
    assert classify_review_gate_command("echo --version; pytest") == "full_test"
    assert classify_review_gate_command("pytest --version | tee log; pytest -q") == "full_test"
    # 非执行旗标须落在该 pytest 调用所在的命令段内。
    assert classify_review_gate_command('pytest -q "a" ; echo --version') == "full_test"


def test_non_execution_form_cannot_hide_a_real_pytest_call() -> None:
    """接力修复（独立审查 P1，subagent_3c3885323858，2026-11-26）：命中只收命令位调用.

    `pytest --version; bash -c 'pytest -q'` 曾被判非执行——引号 / bash -c 载荷里的
    真实调用不在 _PYTEST_CMD_RE 命中之列，「全部非执行」对诱饵 --version 成立。
    命中之外只要还有 pytest 词元，就不得断言全部非执行（回到修复前判定：全量闸面）。
    """
    for command in (
        "pytest --version; bash -c 'pytest -q'",
        "pytest --version; bash -c 'pytest'",
        "pytest --co && sh -c 'pytest'",
        "python -m pytest -h; python -c 'import pytest, sys; pytest.main()'",
        "pytest --version; echo run pytest now",
    ):
        assert classify_review_gate_command(command) == "full_test", command
    # 非调用位置的包名片段不算残留：非执行判定保持。
    for command in (
        "pytest --version; pip install pytest-xdist",
        "pytest --version && pip install pytest_cov",
        'pytest --version "out --help.txt"',
    ):
        assert classify_review_gate_command(command) is None, command
    # 没有命令位命中时本就不归类（口径不变）。
    assert classify_review_gate_command("pip install pytest==8.0.0") is None


def test_non_execution_flag_must_be_an_option_not_quoted_or_passthrough_text() -> None:
    """接力修复（独立审查 P2-3）：旗标文本须是该次调用的选项.

    引号串里的 ` --version`、`--` 之后传给被测程序的 `-h` 不是 pytest 旗标；
    两种形态都真实运行测试。
    """
    assert classify_review_gate_command('pytest "my --version file"') == "full_test"
    assert classify_review_gate_command("pytest -- -h") == "full_test"
    # 选项段里真正的非执行旗标不受引号串影响。
    assert classify_review_gate_command('pytest --version "out --help.txt"') is None
    assert classify_review_gate_command("pytest -q --co") is None


def test_non_execution_forms_agree_with_host_classifier() -> None:
    """EVO-20261125-86a9864e：观测行分类器与 Host 准入分类器对非执行形态口径一致."""
    from llm_loop.tools.review_host_admission import classify_host_shell

    for flag in ("-h", "--help", "--version", "-V", "--co", "--collect-only"):
        command = f"python3 -m pytest {flag}"
        assert classify_review_gate_command(command) is None, flag
        assert classify_host_shell(command) is None, flag
    # 接力修复（独立审查 P1）：藏在引号 / bash -c 载荷里的真实调用，两侧同判全量闸面。
    for command in (
        "pytest --version; bash -c 'pytest -q'",
        "pytest --co && sh -c 'pytest'",
        "python -m pytest -h; python -c 'import pytest, sys; pytest.main()'",
        'pytest "my --version file"',
    ):
        assert classify_review_gate_command(command) == "full_test", command
        assert classify_host_shell(command) == "full_test", command


def test_gate_non_triggers() -> None:
    assert classify_review_gate_command("git status") is None
    assert classify_review_gate_command("grep push file.txt") is None
    assert classify_review_gate_command("ls") is None
    assert classify_review_gate_command("") is None
    # 误报形态（独立审查 subagent_859ec7d661bf C 项）：非命令位置出现关键词。
    assert classify_review_gate_command("echo git push") is None
    assert classify_review_gate_command("grep pytest README.md") is None
    assert classify_review_gate_command("git log --grep push") is None
    assert classify_review_gate_command("cat pytest.txt") is None


def test_review_gate_note_one_line_with_obligation_and_unverified_fact() -> None:
    note = review_gate_note(
        "git_push", "last_verdict=PASS（本会话已落盘 VERDICT 回执）", action_label="git push"
    )
    assert note.count("\n") == 0
    assert note.startswith("[RULE-AI-28 闸]")
    assert "强制前置义务" in note
    assert "last_verdict=PASS" in note
    assert "审查资格未核验" in note
    assert "只提醒不阻断" not in note


@dataclass
class _FakeEvent:
    type: str = "message.appended"
    payload: dict = field(default_factory=dict)


class _FakeStore:
    def __init__(self, events, enabled=True):
        self.events = events
        self.enabled = enabled
        self.appended = []

    def read(self, sid):
        return list(self.events)

    def append(self, sid, event_type, payload):
        self.appended.append((sid, event_type, payload))


def test_probe_finds_last_verdict_receipt_and_writes_event() -> None:
    events = [
        _FakeEvent(payload={"role": "user", "content": "go"}),
        _FakeEvent(payload={"role": "tool", "content": "... VERDICT: PASS\n理由若干"}),
        _FakeEvent(payload={"role": "assistant", "content": "VERDICT: FAIL"}),
    ]
    store = _FakeStore(events)
    audit_calls = []

    def audit(action_type: str, detail_text: str, sid: str) -> None:
        audit_calls.append((action_type, detail_text, sid))

    recorder = make_review_gate_probe(store, lambda: "sess-1", audit)
    fact = recorder({"action_kind": "git_push", "tool": "execute_command"})
    assert fact.startswith("unverified_verdict_text=PASS")
    assert "未核验真实子会话" in fact
    # Observations explicitly do not establish review qualification.
    assert len(store.appended) == 1
    sid, etype, payload = store.appended[0]
    assert sid == "sess-1" and etype == "review_gate_probe"
    assert payload["action_kind"] == "git_push"
    assert payload["machine_fact"] == fact
    assert payload["review_qualification_verified"] is False
    assert "model_declaration" not in payload
    # 同步落 action_trace 审计流（event_stream 统一视图可检索）。
    assert len(audit_calls) == 1
    at, dt, asid = audit_calls[0]
    assert at == "review_gate_probe" and asid == "sess-1"
    assert "git_push" in dt and "machine_fact" in dt


def test_probe_reports_none_found_when_no_verdict() -> None:
    store = _FakeStore([_FakeEvent(payload={"role": "tool", "content": "ok"})])
    recorder = make_review_gate_probe(store, lambda: "sess-1")
    fact = recorder({"action_kind": "full_test", "tool": "execute_command"})
    assert fact.startswith("none_found")
    assert store.appended and store.appended[0][1] == "review_gate_probe"


def test_probe_observation_errors_do_not_establish_review_qualification() -> None:
    class _Boom:
        enabled = True

        def read(self, sid):
            raise RuntimeError("disk gone")

        def append(self, *a, **k):
            raise RuntimeError("append gone")

    recorder = make_review_gate_probe(_Boom(), lambda: "sess-1")
    fact = recorder({"action_kind": "git_push", "tool": "execute_command"})
    assert fact.startswith("unknown")
    # Unavailable telemetry still supplies no review qualification.
    recorder2 = make_review_gate_probe(None, lambda: "")
    assert recorder2({"action_kind": "git_push"}).startswith("unknown")


def test_execute_command_gate_line_injected(tmp_path: Path) -> None:
    """execute_command 回执注入闸提示行（无 recorder 时机器事实为 unknown）。"""
    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    tool = ExecuteCommandTool(timeout_s=10, review_gate_recorder=None)
    line = tool._review_gate_line("git push origin main")
    assert line.startswith("[RULE-AI-28 闸]")
    assert "git push" in line and "unknown（未注入探测器）" in line
    # 非触发面返回空串（不注入）。
    assert tool._review_gate_line("git status") == ""


def test_execute_command_full_test_receipt_carries_gate(tmp_path: Path) -> None:
    """全量 pytest 命令的成功回执必须携带闸提示行（只提醒，不改变退出语义）。"""
    from llm_loop.core.message import ToolResultStatus
    from llm_loop.tools.builtin.execute_command import ExecuteCommandTool

    tool = ExecuteCommandTool(timeout_s=30)
    # 用 echo 模拟 pytest 不行——分类按命令文本。EVO-20261125-86a9864e 起
    # `pytest --version` 属非执行形态、不再归类全量测试（见下方反向断言），
    # 故在临时目录里放一个必过用例，跑一次真实但最小的全量 pytest 取证。
    (tmp_path / "test_ok.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    result = tool.execute(command="pytest -q -p no:cacheprovider", workdir=str(tmp_path))
    assert result.status == ToolResultStatus.SUCCESS
    assert "[RULE-AI-28 闸]" in result.content
    assert "全量 pytest" in result.content
    # 反向：非执行形态只打印版本，不再产生「动作=全量 pytest」观测行。
    probed = tool.execute(command="pytest --version", workdir=str(tmp_path))
    assert probed.status == ToolResultStatus.SUCCESS
    assert "[RULE-AI-28 闸]" not in probed.content


def test_service_control_publish_gate_line() -> None:
    from llm_loop.tools.builtin.service_control import ServiceControlTool

    tool = ServiceControlTool.__new__(ServiceControlTool)
    tool._review_gate_recorder = None
    line = tool._review_gate_line()
    assert line.startswith("[RULE-AI-28 闸]")
    assert "service_control publish" in line
    assert "unknown（未注入探测器）" in line
    assert "非文稿发表" in line


def test_json_or_cross_gate_pass_text_never_establishes_review_qualification() -> None:
    for content in (
        '{"gate":"code","reviewer":"subagent_example","verdict":"PASS","artifact_sha256":"old"}',
        '{"gate":"article","reviewer":"subagent_example","verdict":"PASS","artifact_sha256":"other"}',
        "File example only: VERDICT: PASS",
    ):
        store = _FakeStore([_FakeEvent(payload={"role": "tool", "content": content})])
        fact = make_review_gate_probe(store, lambda: "sess-1")({"action_kind": "git_push"})
        assert fact.startswith("unverified_verdict_text=PASS")
        assert store.appended[-1][2]["review_qualification_verified"] is False


def test_full_test_note_keeps_development_independent_of_review():
    note = review_gate_note("full_test", "unknown", action_label="bash scripts/ci_gate.sh")
    assert "开发增量先定向回归" in note and "官方 R9 检查可与审查并行" in note
    assert "不阻断其他开发" in note and "不是审查通过凭据或免审许可" in note
