"""Enhanced-TTY transcript blocks: previews, /expand, code and diff projection."""
from __future__ import annotations

import io
import re
import sys
from types import SimpleNamespace

import pytest

from llm_loop.llm.client import StreamDelta, ToolResultInfo, ToolRoundInfo
from llm_loop.terminal.blocks import MAX_STORED_DETAIL, TranscriptLog, build_block
from llm_loop.terminal.editor import Composer
from llm_loop.terminal.presentation import Presenter
from llm_loop.terminal.settings import UISettings
from llm_loop.terminal.shell import _dispatch_local, _session_tool_detail


class TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def _visible(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)


def _enhanced(monkeypatch: pytest.MonkeyPatch, *, no_color: bool = False) -> None:
    monkeypatch.setattr(
        "llm_loop.terminal.presentation.legacy_env_snapshot",
        lambda: {"TERM": "xterm-256color", **({"NO_COLOR": "1"} if no_color else {})},
    )
    monkeypatch.setattr(
        "llm_loop.terminal.markdown.legacy_env_snapshot",
        lambda: {"NO_COLOR": "1"} if no_color else {},
    )
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLORTERM", "truecolor")


def test_block_preview_truncation_hint_and_expand_selection():
    detail = "line1\nline2\nline3\nline4\nline5\n"
    block = build_block("tool", "read_file · success · 1ms · 30 chars", detail,
                        ref="c1", width=80)
    assert block.preview == ["line1", "line2", "line3"]
    assert block.hint == "… +2 lines (Ctrl+O to expand)"
    log = TranscriptLog()
    assert log.add(block) == 1
    assert log.select([]) == [(1, block)]
    with pytest.raises(ValueError, match="outside"):
        log.select(["9"])
    with pytest.raises(ValueError, match=r"/expand \[INDEX\|all\]"):
        log.select(["--all"])
    block.expanded = True
    assert log.select([]) == []
    long_block = build_block("thinking", "Thinking · 1 chars", "x" * (MAX_STORED_DETAIL + 5),
                             width=80)
    assert long_block.truncated and len(long_block.detail) == MAX_STORED_DETAIL


def test_tool_result_folds_output_and_keeps_expansion_source(monkeypatch):
    out, err = TTY(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    _enhanced(monkeypatch)
    log = TranscriptLog()
    content = "alpha\nbeta\ngamma\ndelta\nepsilon\n"
    view = Presenter(plain=False, width=100, blocks=log,
                     detail_source=lambda call_id: content if call_id == "c1" else None)
    view.delta(StreamDelta(text="# Title\n\n"))
    view.delta(StreamDelta(tool_round=ToolRoundInfo("read_file", 1, "SECRET_ARG", "c1")))
    view.delta(StreamDelta(tool_result=ToolResultInfo(
        "read_file", "c1", "success", 12.4, len(content))))
    text = err.getvalue()
    assert "⏺ read_file" in text
    assert "⎿  read_file · success · 12ms · 31 chars" in text
    # Tool output is folded by default: one expand line, no preview body.
    assert "alpha" not in text
    assert "     ▸ 5 lines (Ctrl+O to expand)" in text
    assert "SECRET_ARG" not in text + out.getvalue()
    assert len(log.blocks) == 1 and log.blocks[0].ref == "c1"
    assert log.blocks[0].detail == content
    assert log.blocks[0].hint == "▸ 5 lines (Ctrl+O to expand)"


def test_plain_mode_never_adds_block_preview(monkeypatch):
    out, err = TTY(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    _enhanced(monkeypatch)
    log = TranscriptLog()
    view = Presenter(plain=True, blocks=log, detail_source=lambda _call_id: "alpha\nbeta\n")
    view.started("sid", "g")
    view.delta(StreamDelta(tool_result=ToolResultInfo("read_file", "c1", "success", 1.0, 11)))
    text = err.getvalue()
    assert "[tool read_file: success]" in text
    assert "alpha" not in text and "Ctrl+O" not in text
    assert log.blocks == []
    assert view.blocks is None


def test_reasoning_streams_inline_and_answer_stays_stdout_only(monkeypatch):
    out, err = TTY(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    _enhanced(monkeypatch)
    log = TranscriptLog()
    view = Presenter(plain=False, blocks=log, width=100)
    view.started("sid", "g")
    view.delta(StreamDelta(reasoning="secret "))
    view.delta(StreamDelta(reasoning="chain"))
    assert view.finish(SimpleNamespace(
        final_answer="done", session_id="sid", rounds=0, model_used="fake",
        tokens_in=0, tokens_out=0, fallback_receipt="")) == 0
    # The thinking chain is shown inline on stderr; stdout remains answer-only
    # and no collapsed thinking summary is emitted.
    assert "✻ Thinking" in err.getvalue()
    assert "secret chain" in err.getvalue()
    assert "secret chain" not in out.getvalue()
    assert "Ctrl+O to expand" not in err.getvalue()
    assert [block.kind for block in log.blocks] == ["answer"]


def test_plain_text_and_jsonl_never_show_reasoning_body(monkeypatch):
    out, err = TTY(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    _enhanced(monkeypatch)
    plain_view = Presenter(plain=True)
    plain_view.started("sid", "g")
    plain_view.delta(StreamDelta(reasoning="secret chain"))
    assert "secret chain" not in err.getvalue() + out.getvalue()

    out.truncate(0), out.seek(0)
    jsonl_view = Presenter("jsonl")
    jsonl_view.started("sid", "g")
    jsonl_view.delta(StreamDelta(reasoning="secret chain"))
    payload = out.getvalue()
    assert "reasoning_activity" in payload
    assert "secret chain" not in payload


def test_closed_fence_uses_syntax_color_and_keeps_visible_text(monkeypatch):
    output = TTY()
    monkeypatch.setattr(sys, "stdout", output)
    _enhanced(monkeypatch)
    view = Presenter(plain=False)
    view.started("sid", "g")
    source = "```python\ndef answer():\n    return 42\n```\n"
    view.delta(StreamDelta(text=source))
    assert view.finish(SimpleNamespace(
        final_answer=source, session_id="sid", rounds=1, model_used="fake",
        tokens_in=0, tokens_out=0, fallback_receipt="")) == 0
    raw = output.getvalue()
    assert "\x1b[" in raw
    visible = _visible(raw)
    assert "def answer():" in visible and "    return 42" in visible
    assert raw.count("```python") == 1


def test_diff_fence_renders_stats_gutters_and_color(monkeypatch):
    output = TTY()
    monkeypatch.setattr(sys, "stdout", output)
    _enhanced(monkeypatch)
    view = Presenter(plain=False)
    view.started("sid", "g")
    source = (
        "```diff\n"
        "diff --git a/x.py b/x.py\n"
        "--- a/x.py\n"
        "+++ b/x.py\n"
        "@@ -1,2 +1,2 @@\n"
        " context\n"
        "-old\n"
        "+new\n"
        "```\n"
    )
    view.delta(StreamDelta(text=source))
    view.finish(SimpleNamespace(
        final_answer=source, session_id="sid", rounds=1, model_used="fake",
        tokens_in=0, tokens_out=0, fallback_receipt=""))
    raw = output.getvalue()
    visible = _visible(raw)
    assert "diff · 1 file(s) · +1 −1 · 1 hunk(s)" in visible
    assert "context" in visible and "-old" in visible and "+new" in visible
    assert "│" in visible
    assert re.search(r"\x1b\[[0-9;]*(?:32|92|38;5;2|38;2;)[0-9;]*m", raw)
    assert re.search(r"\x1b\[[0-9;]*(?:31|91|38;5;1|38;2;)[0-9;]*m", raw)


def test_expand_command_prints_detail_once_and_marks_block(tmp_path, capsys):
    composer = Composer(UISettings(plain=True), tmp_path)
    log = composer.blocks_for("sid")
    composer.record_source = lambda _sid: {"messages": []}
    log.add(build_block("tool", "read_file · success · 1ms · 24 chars",
                        "alpha\nbeta\ngamma\ndelta\n", ref="c1", width=80))
    session = SimpleNamespace(session_id="sid")
    assert _dispatch_local(object(), session, "/expand", [], composer)
    out = capsys.readouterr().out
    assert "── expand 1/1 · tool · read_file · success" in out
    assert "alpha" in out and "delta" in out
    assert log.blocks[0].expanded is True
    assert _dispatch_local(object(), session, "/expand", [], composer)
    assert "No collapsed transcript blocks to expand." in capsys.readouterr().out
    assert _dispatch_local(object(), session, "/expand", ["1"], composer)
    assert "alpha" in capsys.readouterr().out
    assert composer.draft == ""


def test_preinput_consumes_expand_without_queueing_draft(tmp_path, capsys):
    composer = Composer(UISettings(plain=True), tmp_path)
    log = composer.blocks_for("sid")
    log.add(build_block("tool", "read_file · success · 1ms · 30 chars",
                        "alpha\nbeta\ngamma\ndelta\n", ref="c1", width=80))
    composer.draft = "next message"
    assert composer._consume_record_command("sid", "/expand") is True
    assert "alpha" in capsys.readouterr().out
    assert composer.draft == "next message"
    assert log.blocks[0].expanded is True


def test_ctrl_o_binding_returns_expand_and_preserves_draft(tmp_path):
    composer = Composer(UISettings(), tmp_path)
    composer.draft = "keep me"
    bindings = composer._bindings().get_bindings_for_keys(("c-o",))
    assert bindings
    calls: dict[str, object] = {}

    class Buffer:
        text = "typed draft"

    class App:
        def exit(self, result=None):
            calls["result"] = result

    bindings[0].handler(SimpleNamespace(current_buffer=Buffer(), app=App()))
    assert calls["result"] == "/expand"
    assert composer.draft == "typed draft"


def test_session_tool_detail_matches_exact_tool_call_id():
    raw = {"messages": [
        {"role": "assistant", "content": "calling"},
        {"role": "tool", "tool_call_id": "c1", "content": "OUTPUT"},
        {"role": "tool", "tool_call_id": "c2", "content": ""},
    ]}
    engine = SimpleNamespace(session=SimpleNamespace(
        load=lambda _sid: SimpleNamespace(to_dict=lambda: raw)))
    assert _session_tool_detail(engine, "sid", "c1") == "OUTPUT"
    assert _session_tool_detail(engine, "sid", "c2") is None
    assert _session_tool_detail(engine, "sid", "missing") is None
    assert _session_tool_detail(engine, "sid", "") is None


def test_turn_presenter_wires_persisted_session_detail(monkeypatch, tmp_path):
    from llm_loop.terminal.shell import _turn_presenter

    out, err = TTY(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    _enhanced(monkeypatch)
    composer = Composer(UISettings(), tmp_path)
    detail = "saved line 1\nsaved line 2\nsaved line 3\nsaved line 4\n"
    raw = {"messages": [{"role": "tool", "tool_call_id": "c1", "content": detail}]}
    engine = SimpleNamespace(session=SimpleNamespace(
        load=lambda _sid: SimpleNamespace(to_dict=lambda: raw)))
    view = _turn_presenter(engine, "sid", composer)
    assert view.blocks is composer.blocks_for("sid")
    view.delta(StreamDelta(tool_result=ToolResultInfo(
        "read_file", "c1", "success", 5.0, len(detail))))
    assert "saved line 1" not in err.getvalue()
    assert "▸ 4 lines (Ctrl+O to expand)" in err.getvalue()
    assert composer.blocks_for("sid").blocks[0].detail == detail
