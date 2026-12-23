"""P1 terminal status/capabilities, approval diff preview and full-screen extras."""
from __future__ import annotations

import io
import json
import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_loop.terminal.capabilities import (
    capability_summary,
    detect_capabilities,
    hyperlink,
)
from llm_loop.terminal.editor import (
    COMMAND_GROUPS,
    COMMANDS,
    Composer,
    palette_text,
    spinner_phase_label,
)
from llm_loop.terminal.settings import UISettings
from llm_loop.terminal.status import collect_status


class TTY(io.StringIO):
    columns = 120

    def isatty(self) -> bool:
        return True


def _visible(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)


def test_capability_negotiation_color_theme_and_links():
    caps = detect_capabilities({
        "TERM": "xterm-256color", "COLORTERM": "truecolor", "COLORFGBG": "15;0",
        "TERM_PROGRAM": "iTerm.app",
    }, isatty=True, size=(120, 40))
    assert caps.color == "truecolor" and caps.color_system == "truecolor"
    assert caps.dark is True and caps.theme_auto == "dark"
    assert caps.hyperlinks and caps.osc52 and caps.images == "iterm2"
    linked = hyperlink("docs", "https://example.com", caps)
    assert linked.startswith("\x1b]8;;https://example.com") and "docs" in linked

    plain = detect_capabilities({"TERM": "xterm-256color"}, isatty=True)
    assert plain.color == "256" and plain.color_system == "256"
    assert plain.dark is None and plain.theme_auto == "auto"
    assert not plain.hyperlinks and plain.images == "none"
    assert hyperlink("docs", "https://example.com", plain) == "docs"

    no_color = detect_capabilities({"TERM": "xterm-256color", "NO_COLOR": "1"}, isatty=True)
    assert no_color.color_system is None and no_color.no_color
    dumb = detect_capabilities(
        {"TERM": "dumb", "COLORTERM": "truecolor", "KITTY_WINDOW_ID": "1"}, isatty=True,
    )
    assert dumb.dumb and not dumb.tty and dumb.color == "none" and dumb.color_system is None
    piped = detect_capabilities({"TERM": "xterm-256color"}, isatty=False)
    assert piped.color == "none" and not piped.osc52 and not piped.hyperlinks
    assert "color=" in capability_summary(caps)


def test_status_facts_and_toolbar_expose_pinned_slots(tmp_path, monkeypatch):
    from llm_loop.terminal import status as status_mod

    monkeypatch.setattr(status_mod, "git_branch", lambda _workspace: "main")
    engine = SimpleNamespace(
        _run_state=lambda: SimpleNamespace(
            last_request_usage={"context_used_ratio": 0.42}),
        registry=SimpleNamespace(exec_mode="readonly", _approval_callback=lambda *_: False),
    )
    facts = collect_status(engine, tmp_path)
    assert facts["context"] == "ctx 42%" and facts["perm"] == "perm readonly/ask"
    assert facts["branch"] == "main"
    composer = Composer(UISettings(), tmp_path)
    composer.status_source = lambda: {**facts, "cwd": "repo"}
    bar = composer._toolbar("sid12345", "glm/glm-5.3", 160)
    for token in ("repo", "git main", "ctx 42%", "perm readonly/ask",
                  "glm/glm-5.3", "F1 keys"):
        assert token in bar
    unknown = collect_status(SimpleNamespace(), tmp_path)
    assert unknown["context"] == "ctx n/a" and "no-approval" in unknown["perm"]


def test_spinner_phase_rotates_verbs_for_thinking_only():
    labels = {spinner_phase_label("Thinking", t / 10) for t in range(40)}
    assert "Thinking" in labels and len(labels) > 1
    assert spinner_phase_label("tool read_file", 1.0) == "tool read_file"
    assert spinner_phase_label("Writing", 1.0) in {"Writing", "Composing", "Drafting"}


def test_approval_panel_previews_embedded_diff_and_numbered_options(monkeypatch):
    from llm_loop.terminal.approval import Approval, _print_approval

    err = TTY()
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr("llm_loop.terminal.approval.legacy_env_snapshot",
                        lambda: {"TERM": "xterm-256color"})
    monkeypatch.setattr("llm_loop.terminal.markdown.legacy_env_snapshot",
                        lambda: {"TERM": "xterm-256color"})
    patch = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n"
             "@@ -1 +1 @@\n-old\n+new\n")
    arguments = json.dumps({"path": "a.py", "diff": patch})
    _print_approval(Approval("apply_patch", arguments))
    visible = _visible(err.getvalue())
    assert "diff · 1 file(s) · +1 −1 · 1 hunk(s)" in visible
    assert "+new" in visible and "apply_patch" in visible
    assert "1) allow once (y/yes)" in visible and "2) deny" in visible
    assert "a.py" in visible


def test_command_groups_cover_commands_and_at_completion_fuzzes_with_metadata_preview(tmp_path):
    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document

    text = palette_text()
    grouped = [name for _, names in COMMAND_GROUPS for name in names]
    assert set(grouped) == set(COMMANDS) and len(grouped) == len(COMMANDS)
    assert "[Records]" in text and "/expand" in text and "/status" in text
    (tmp_path / "README.md").write_text("hello\n", encoding="utf-8")
    (tmp_path / "folder").mkdir()
    composer = Composer(UISettings(), tmp_path)
    completer = composer._completer()

    def complete(value: str) -> list:
        return list(completer.get_completions(
            Document(value, cursor_position=len(value)),
            CompleteEvent(completion_requested=True),
        ))

    slash = {row.text: str(row.display_meta) for row in complete("/sta")}
    assert "Help · " in slash["/status"]
    files = {row.text: str(row.display_meta) for row in complete("@rdme")}
    assert "@README.md" in files
    assert "not attached · preview:" in files["@README.md"]
    dirs = {row.text: str(row.display_meta) for row in complete("@fold")}
    assert "directory; not attached · preview: dir" in dirs["@folder/"]


def test_copy_text_falls_back_to_negotiated_osc52(tmp_path, monkeypatch):
    from llm_loop.terminal.records import copy_text

    out = TTY()
    monkeypatch.setattr("llm_loop.terminal.records.sys.stdout", out)
    monkeypatch.setattr("llm_loop.terminal.records.shutil.which", lambda _name: None)
    monkeypatch.setattr("llm_loop.terminal.records.sys.platform", "linux")
    monkeypatch.setattr("llm_loop.terminal.capabilities.legacy_env_snapshot",
                        lambda: {"TERM": "xterm-kitty", "KITTY_WINDOW_ID": "1"})
    ok, message = copy_text("hello")
    assert ok and "OSC 52" in message
    assert "\x1b]52;c;" in out.getvalue()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY required")
def test_fullscreen_search_fold_copy_restores_terminal(tmp_path: Path) -> None:
    pytest.importorskip("prompt_toolkit")
    import pty
    import termios

    master, slave = pty.openpty()
    original = termios.tcgetattr(slave)
    root = Path(__file__).resolve().parents[2]
    env = dict(os.environ, TERM="xterm-256color", PROMPT_TOOLKIT_NO_CPR="1",
               PYTHONPATH=str(root / "src"))
    script = (
        "from llm_loop.terminal.fullscreen import open_viewer; "
        "from llm_loop.terminal.records import RecordBrowser; "
        "raw={'messages':[{'role':'user','content':'needle one'},"
        "{'role':'assistant','content':'\\n'.join(f'line {i}' for i in range(30))}]}; "
        "ok=open_viewer(lambda: raw, RecordBrowser(), "
        "copy_text=lambda t: (True, 'COPY_CONFIRMED')); "
        "print('VIEWER_CLOSED', ok, flush=True); "
        "answer=input('COOKED> '); print('ECHO:'+answer, flush=True)"
    )
    proc = subprocess.Popen(
        [sys.executable, "-B", "-c", script], cwd=tmp_path, env=env,
        stdin=slave, stdout=slave, stderr=slave,
    )
    seen = bytearray()

    def receive(needle: bytes, timeout: float = 8.0) -> None:
        deadline = time.monotonic() + timeout
        while needle not in seen and time.monotonic() < deadline:
            if select.select([master], [], [], 0.06)[0]:
                try:
                    seen.extend(os.read(master, 65536))
                except OSError:
                    break
        assert needle in seen, seen.decode(errors="replace")[-1500:]

    try:
        receive(b"LFL transcript")
        os.write(master, b"/")
        receive(b"search: type text")
        os.write(master, b"needle\r")
        receive(b"needle one")
        os.write(master, b"z")
        receive(b"show summary lines")
        os.write(master, b"y")
        receive(b"COPY_CONFIRMED")
        os.write(master, b"q")
        receive(b"VIEWER_CLOSED True")
        receive(b"COOKED> ")
        os.write(master, b"ok\r")
        receive(b"ECHO:ok")
        proc.wait(timeout=3)
        assert proc.returncode == 0
        assert termios.tcgetattr(slave) == original
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
        os.close(master)
        os.close(slave)
