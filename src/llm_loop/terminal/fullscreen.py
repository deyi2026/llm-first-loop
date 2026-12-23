"""Opt-in, read-only alternate-screen transcript viewer for actual TTYs.

The viewer neither acquires an Engine/Provider nor has a submission path. It
reads a snapshot on refresh and keeps the original composer buffer untouched.
Interactive extras (search, fold, copy, jump-to-latest, live follow) operate
only on the read-only snapshot; nothing is written back to the session.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import cast

from llm_loop.terminal.presentation import safe_text
from llm_loop.terminal.records import RecordBrowser
from llm_loop.terminal.state import saved_terminal

FOLD_LINES = 12


def open_viewer(
    source: Callable[[], dict],
    browser: RecordBrowser,
    *,
    live_updates: Callable[[], int] | None = None,
    on_app: Callable[[object | None], None] | None = None,
    copy_text: Callable[[str], tuple[bool, str]] | None = None,
) -> bool:
    """Run a real full-screen viewer; False means the caller must use text mode."""
    import sys

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    try:
        from prompt_toolkit import Application
        from prompt_toolkit.buffer import Buffer
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
        from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
        from prompt_toolkit.patch_stdout import patch_stdout
    except ImportError:
        return False
    if copy_text is None:
        from llm_loop.terminal.records import copy_text as _copy_text

        copy_text = _copy_text

    state: dict[str, object] = {
        "at": 0.0, "raw": {"messages": []}, "message": "", "exit": False,
        "searching": False, "folded": False, "last_text": "",
    }
    search_buffer = Buffer(multiline=False)

    def snapshot(*, force: bool = False) -> dict:
        now = time.monotonic()
        if force or now - cast(float, state["at"]) >= 0.35:
            try:
                data = source()
                if not isinstance(data, dict) or not isinstance(data.get("messages", []), list):
                    raise ValueError("Invalid stored transcript")
                state["raw"] = data
                state["message"] = ""
            except (OSError, ValueError, TypeError) as exc:
                state["message"] = f"[read-only snapshot unavailable: {type(exc).__name__}]"
            state["at"] = now
        return state["raw"]  # type: ignore[return-value]

    keys = KeyBindings()
    search_keys = KeyBindings()
    app = None
    content_window = None
    search_window = None
    not_searching = Condition(lambda: not bool(state["searching"]))

    def folded_text(text: str) -> str:
        lines = text.splitlines()
        if len(lines) <= FOLD_LINES + 2:
            return text
        hidden = len(lines) - FOLD_LINES
        return "\n".join([*lines[:FOLD_LINES], f"… +{hidden} lines (z to expand)"])

    def content() -> str:
        raw = snapshot()
        try:
            text = safe_text(browser.navigate(raw, ["show"]))
        except (ValueError, TypeError, KeyError):
            return "[transcript content unavailable]"
        state["last_text"] = text
        if state["folded"] and browser.mode == "content":
            return folded_text(text)
        return text

    def header() -> str:
        snapshot()
        updates = int(live_updates()) if live_updates is not None else 0
        fold = " · FOLD" if state["folded"] else ""
        return (
            f" LFL transcript · +{browser.new_messages} saved · "
            f"+{updates} live stream updates (not saved messages) · "
            f"{'FOLLOW' if browser.follow_latest else 'PAUSED'}{fold} "
        )

    def command(action: str) -> None:
        raw = snapshot(force=True)
        try:
            result = browser.navigate(raw, [action])
            if action == "search" and isinstance(result, str) and result.startswith("No "):
                state["message"] = result
        except ValueError as exc:
            state["message"] = f"[navigation unavailable: {type(exc).__name__}]"
        if app is not None:
            app.invalidate()

    def close_search() -> None:
        state["searching"] = False
        if app is not None and content_window is not None:
            app.layout.focus(content_window)
            app.invalidate()

    @search_keys.add("enter")
    def apply_search(event) -> None:
        query = event.current_buffer.text.strip()
        event.current_buffer.reset()
        state["searching"] = False
        if query:
            raw = snapshot(force=True)
            try:
                result = browser.navigate(raw, ["search", query])
                state["message"] = (result if isinstance(result, str)
                                    and result.startswith("No ") else f"search: {query}")
            except ValueError as exc:
                state["message"] = f"[search unavailable: {type(exc).__name__}]"
        close_search()

    @search_keys.add("escape")
    def cancel_search(event) -> None:
        event.current_buffer.reset()
        close_search()

    @keys.add("q", filter=not_searching)
    @keys.add("escape", filter=not_searching)
    @keys.add("c-c", filter=not_searching)
    def quit_viewer(event) -> None:
        event.app.exit()

    @keys.add("/", filter=not_searching)
    def start_search(event) -> None:
        search_buffer.reset()
        state["searching"] = True
        state["message"] = "search: type text and press Enter; Esc cancels"
        if app is not None and search_window is not None:
            app.layout.focus(search_window)
            app.invalidate()

    @keys.add("z", filter=not_searching)
    def toggle_fold(event) -> None:
        state["folded"] = not bool(state["folded"])
        state["message"] = "folded: show summary lines" if state["folded"] else "expanded"
        if app is not None:
            app.invalidate()

    @keys.add("y", filter=not_searching)
    def copy_view(event) -> None:
        text = str(state.get("last_text") or "")
        if not text:
            state["message"] = "nothing to copy"
        else:
            ok, message = copy_text(text)
            state["message"] = message if ok else f"[{message}]"
        if app is not None:
            app.invalidate()

    for key, action in (
        ("j", "next"), ("k", "prev"), ("down", "next"), ("up", "prev"),
        ("n", "page"), ("p", "back"), ("pagedown", "page"), ("pageup", "back"),
        ("l", "right"), ("h", "left"), ("right", "right"), ("left", "left"),
        ("d", "diff"), ("i", "details"), ("c", "content"),
        ("g", "latest"), ("G", "latest"), ("end", "latest"),
        ("f", "follow"), ("r", "show"),
    ):
        keys.add(key, filter=not_searching)(lambda event, action=action: command(action))

    search_window = Window(height=1, content=BufferControl(
        buffer=search_buffer, key_bindings=search_keys,
    ))
    content_window = Window(
        content=FormattedTextControl(content, focusable=True), wrap_lines=False,
    )
    layout = Layout(HSplit([
        Window(height=1, content=FormattedTextControl(header), style="reverse"),
        content_window,
        ConditionalContainer(search_window, filter=Condition(lambda: bool(state["searching"]))),
        Window(height=1, content=FormattedTextControl(
            lambda: str(state["message"]) or
            " / search · j/k record · n/p page · h/l columns · g/G latest · f follow · "
            "z fold · y copy · d diff · i details · c content · r refresh · q/Esc exit "
        ), style="reverse"),
    ]))
    app = Application(layout=layout, key_bindings=keys,
                      full_screen=True, mouse_support=False, erase_when_done=True)
    stop = threading.Event()

    def refresher() -> None:
        while not stop.wait(0.35):
            if browser.follow_latest and app is not None:
                with suppress(Exception):
                    app.invalidate()

    thread = threading.Thread(target=refresher, name="lfl-fullscreen-follow", daemon=True)
    if on_app:
        on_app(app)
    try:
        thread.start()
        with saved_terminal(), patch_stdout():
            app.run()
    finally:
        stop.set()
        if on_app:
            on_app(None)
    return True
