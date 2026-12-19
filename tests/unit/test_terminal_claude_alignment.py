"""Claude-style terminal presentation: banner, footer, tool lines, approval."""
from __future__ import annotations

import io
import os
import sys
import time
from types import SimpleNamespace

from llm_loop.llm.client import StreamDelta, ToolResultInfo, ToolRoundInfo
from llm_loop.terminal.approval import Approval, _print_approval
from llm_loop.terminal.chrome import print_welcome
from llm_loop.terminal.editor import COMMANDS, Composer
from llm_loop.terminal.presentation import Presenter
from llm_loop.terminal.settings import UISettings


class TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_plain_welcome_keeps_one_line_contract(capsys):
    print_welcome(UISettings(plain=True), session_id="sid", model="m", workspace="/w")
    assert capsys.readouterr().out.strip() == "LFL · session sid · /help · /keys · /exit"


def test_enhanced_welcome_panel_shows_session_model_and_tips(monkeypatch):
    out = TTY()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr("llm_loop.terminal.chrome.legacy_env_snapshot",
                        lambda: {"NO_COLOR": "1"})
    monkeypatch.setattr("llm_loop.terminal.chrome.shutil.get_terminal_size",
                        lambda *a, **k: os.terminal_size((140, 24)))
    print_welcome(UISettings(width=100), session_id="33b9a6e8-full",
                  model="glm/glm-5.3", workspace="/repo")
    text = out.getvalue()
    assert "Welcome back!" in text
    assert "33b9a6e8-full" in text and "glm/glm-5.3" in text
    assert "Tips for getting started" in text and "/status" in text
    assert "╭" in text and "╰" in text


def test_toolbar_tracks_live_run_phase_and_settled_elapsed(tmp_path):
    composer = Composer(UISettings(), tmp_path)
    composer._preinput_active = True
    composer._run_active = True
    composer._run_started = time.monotonic() - 1.2
    composer._run_phase = "tool read_file"
    live = composer._toolbar("sid", "glm/glm-5.3", 140)
    assert "tool read_file" in live and "Ctrl+C interrupt" in live
    assert "NEXT TURN DRAFT · run active" in live
    assert "glm/glm-5.3" in live and "F1 keys" in live
    composer._run_active = False
    composer._preinput_run_settled = True
    composer._run_elapsed = 2.5
    settled = composer._toolbar("sid", "glm/glm-5.3", 140)
    assert "✔ run settled · 2.5s" in settled
    assert "NEXT TURN DRAFT · run settled" in settled


def test_styled_tool_lines_never_print_arguments(monkeypatch):
    out, err = TTY(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr("llm_loop.terminal.presentation.legacy_env_snapshot",
                        lambda: {"TERM": "xterm-256color"})
    view = Presenter(plain=False, width=100)
    view.delta(StreamDelta(tool_round=ToolRoundInfo("read_file", 1, "SECRET_ARG", "c1")))
    view.delta(StreamDelta(tool_result=ToolResultInfo("read_file", "c1", "success", 12.4, 345)))
    text = err.getvalue()
    assert "⏺ read_file" in text
    assert "⎿  read_file · success · 12ms · 345 chars" in text
    assert "SECRET_ARG" not in text


def test_presenter_phase_hook_reports_phase_transitions():
    phases: list[str] = []
    view = Presenter("text", stream=True, plain=True, phase_hook=phases.append)
    view.delta(StreamDelta(tool_round=ToolRoundInfo("exec", 1, "", "c")))
    view.delta(StreamDelta(tool_result=ToolResultInfo("exec", "c", "success", 1.0, 10)))
    view.delta(StreamDelta(reasoning="hidden"))
    assert phases[0] == "tool exec"
    assert "Thinking" in phases
    assert "hidden" not in phases


def test_status_command_reports_session_model_and_workspace(capsys, tmp_path):
    from llm_loop.terminal.shell import _dispatch_local

    assert "/status" in COMMANDS
    session = SimpleNamespace(
        session_id="s-full", model_override=None,
        to_dict=lambda: {"messages": [{"role": "user", "content": "hi"}]},
    )
    engine = SimpleNamespace(_default_model_label=lambda: "glm/glm-5.3")
    composer = Composer(UISettings(), tmp_path)
    assert _dispatch_local(engine, session, "/status", [], composer) is True
    out = capsys.readouterr().out
    assert "LFL CLI status" in out
    assert "session    s-full" in out
    assert "glm/glm-5.3" in out
    assert str(tmp_path) in out
    assert "messages   1" in out


def test_approval_panel_keeps_complete_arguments_visible(monkeypatch):
    err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", err)
    arguments = "command: " + "z" * 300 + "\nline-2-secret"
    _print_approval(Approval("execute_command", arguments))
    text = err.getvalue()
    assert "approval required — deny by default" in text
    assert "execute_command" in text and "line-2-secret" in text
    assert text.count("z") == 300
