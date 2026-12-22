"""Marshal the existing native approval callback to the CLI input owner."""
from __future__ import annotations

import json
import queue
import signal
import sys
import threading
from dataclasses import dataclass, field

from llm_loop.runtime.resolver import legacy_env_snapshot
from llm_loop.terminal.capabilities import detect_capabilities
from llm_loop.terminal.presentation import safe_text
from llm_loop.terminal.state import saved_terminal


def _approval_diff(arguments: str) -> str | None:
    """Return the exact diff text embedded in the arguments, if present."""
    from llm_loop.terminal.markdown import looks_like_diff

    if looks_like_diff(arguments):
        return arguments
    try:
        parsed = json.loads(arguments)
    except (ValueError, TypeError):
        return None
    found: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, str):
            if looks_like_diff(value):
                found.append(value)
            return
        if isinstance(value, dict):
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(parsed)
    return found[0] if found else None


def _print_diff_preview(arguments: str) -> None:
    diff = _approval_diff(arguments)
    if not diff or not getattr(sys.stderr, "isatty", lambda: False)():
        return
    from llm_loop.terminal.markdown import render_diff

    try:
        columns = getattr(sys.stderr, "columns", 100)
        render_diff(diff, width=min(100, int(columns or 100)),
                    plain=False, file=sys.stderr)
    except Exception:  # noqa: BLE001 - a preview must never block the panel
        return


def _print_approval(item: Approval) -> None:
    """Render the complete tool and arguments before a default-deny decision."""
    tool = safe_text(item.tool)
    arguments = safe_text(item.arguments)
    _print_diff_preview(arguments)
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.text import Text
    except ImportError:
        print(f"\n[approval — deny by default]\ntool: {tool}\n"
              f"arguments (complete):\n{arguments}\n"
              "1) allow once (y)  2) deny (Enter/N/Esc, default)",
              file=sys.stderr, flush=True)
        return
    body = Text()
    body.append("tool: ", style="bold")
    body.append(tool + "\n")
    body.append("arguments (complete):\n", style="bold")
    body.append(arguments + "\n\n")
    body.append("1) allow once (y/yes)  2) deny (Enter/N/Esc, default)", style="bold")
    caps = detect_capabilities(
        legacy_env_snapshot(), isatty=sys.stderr.isatty(),
        size=(getattr(sys.stderr, "columns", 100) or 100, 24),
    )
    no_color = bool(caps.no_color)
    console = Console(
        file=sys.stderr, markup=False, no_color=no_color,
        color_system=(None if no_color or caps.dumb else caps.color_system),
        highlight=False,
    )
    console.print(Panel(
        body, title="⚠ approval required — deny by default", title_align="left",
        border_style="none" if no_color else "yellow", padding=(0, 1),
    ))


@dataclass
class Approval:
    tool: str
    arguments: str
    ready: threading.Event = field(default_factory=threading.Event)
    accepted: bool = False


class ApprovalBridge:
    def __init__(self):
        self.pending = queue.Queue()
        self.closed = threading.Event()
        self.interrupt: threading.Event | None = None

    def __call__(self, tool: str, arguments: str) -> bool:
        if not sys.stdin.isatty() or self.closed.is_set():
            return False
        item = Approval(tool, arguments)
        if threading.current_thread() is threading.main_thread():
            return self._ask(item) and not self.closed.is_set()
        self.pending.put(item)
        while not item.ready.wait(0.1):
            if self.closed.is_set():
                return False
        return item.accepted and not self.closed.is_set()

    def service(self) -> None:
        try:
            item = self.pending.get_nowait()
        except queue.Empty:
            return
        try:
            # A late confirmation after the input owner closes is not an
            # approval. The original request remains denied once closed.
            item.accepted = self._ask(item) and not self.closed.is_set()
        finally:
            item.ready.set()

    def _ask(self, item: Approval) -> bool:
        _print_approval(item)
        previous = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            # No raw tool text is a prompt_toolkit formatting string.
            try:
                from prompt_toolkit import prompt
                from prompt_toolkit.key_binding import KeyBindings
            except ImportError:
                return input("Do you want to proceed with this exact action? [y/N]: ").strip().lower() in {"y", "yes"}
            keys = KeyBindings()

            @keys.add("escape")
            def deny(event):
                event.app.exit(result="no")

            with saved_terminal():
                answer = prompt(
                    "Do you want to proceed with this exact action? [y/N; Esc denies]: ",
                    key_bindings=keys,
                )
            return answer.strip().lower() in {"y", "yes"}
        except (EOFError, KeyboardInterrupt):
            if self.interrupt is not None:
                self.interrupt.set()
            return False
        finally:
            signal.signal(signal.SIGINT, previous)

    def close(self) -> None:
        self.closed.set()
        while True:
            try:
                item = self.pending.get_nowait()
                item.ready.set()
            except queue.Empty:
                break
