"""Enhanced inline composer using prompt_toolkit, with an explicit plain fallback."""
from __future__ import annotations

import importlib.util
import itertools
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Any

from llm_loop.runtime.resolver import legacy_env_snapshot
from llm_loop.terminal.capabilities import detect_capabilities
from llm_loop.terminal.presentation import safe_text
from llm_loop.terminal.settings import ACTIONS, UISettings
from llm_loop.terminal.state import saved_terminal

COMMANDS = {
    "/help": "Commands and input help", "/status": "Session, model and workspace summary",
    "/keys": "Keyboard and focus help",
    "/keymap": "29-action key/focus matrix and remapping status",
    "/new": "New session; old history retained", "/sessions": "List sessions",
    "/resume": "Resume an exact session ID", "/model": "Model catalog or selection",
    "/tasks": "Read-only tasks and child states", "/input": "single or multiline",
    "/theme": "auto/dark/light/high-contrast/mono", "/settings": "Display settings",
    "/transcript": "Readable session transcript", "/raw": "Exact session JSON",
    "/browse": "Browse saved messages, paginate/search/diff",
    "/fullscreen": "Optional read-only full-screen transcript viewer",
    "/details": "Tool/result detail by message index", "/diff": "Stored diff text",
    "/expand": "Expand latest collapsed tool/thinking block",
    "/export": "Export JSON or Markdown to a new file", "/copy": "Copy last answer",
    "/draft": "Stash/restore draft", "/history": "Input history", "/editor": "External editor for local draft", "/render": "Render last answer as Markdown",
    "/redraw": "Repaint composer", "/palette": "Select a local command",
    "/commands": "Select a local command", "/exit": "Exit",
}

KEY_HELP = """Enter submit; completion menu: Enter accepts / submits an exact match; Ctrl+J / Alt+Enter newline
Ctrl+X s submit multiline; trailing backslash + Enter newline
Ctrl+A/E line edges; Ctrl+U/K cut; Ctrl+W/Y word cut/yank; Ctrl+_ undo
Ctrl+P/N history; Ctrl+R search; arrows edit/history; Tab/Shift+Tab completion
Ctrl+X e external editor; Ctrl+X p commands; Ctrl+X n new; Ctrl+X l sessions
Ctrl+X m model; Ctrl+X t tasks; Ctrl+X o details; Ctrl+X y copy; Ctrl+X b draft
Ctrl+X o during a run: browse saved records without submitting the next draft.
Ctrl+O expand the latest collapsed tool/thinking block; /expand [N|all] full detail.
/browse full or /fullscreen: optional read-only alternate-screen viewer (q/Esc exits).
F1 / Ctrl+X ? help; Ctrl+L redraw; Esc closes completion/search
Ctrl+X is a two-key leader (wait for the second key; timeout does nothing).
Ctrl+C running: cancel this generation; composing: stash and clear
Ctrl+D empty composer: exit. Terminal selection/copy, tmux Ctrl+B and Ctrl+S/Q/Z stay native.
Use /input multiline where the terminal cannot distinguish modified Enter.
IME composition depends on the terminal: explicit multiline mode prevents Enter from submitting."""


COMMAND_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Help", ("/help", "/keys", "/keymap", "/status")),
    ("Session", ("/new", "/sessions", "/resume", "/export", "/copy")),
    ("Model", ("/model",)),
    ("Tasks", ("/tasks",)),
    ("Records", ("/transcript", "/raw", "/browse", "/fullscreen", "/details", "/diff", "/expand")),
    ("Input", ("/input", "/draft", "/history", "/editor")),
    ("Display", ("/theme", "/settings", "/render", "/redraw", "/palette", "/commands")),
    ("Exit", ("/exit",)),
)


def palette_text() -> str:
    """Grouped command list; every COMMANDS entry appears exactly once."""
    grouped = {name for _, names in COMMAND_GROUPS for name in names}
    if grouped != set(COMMANDS):
        raise ValueError("CLI command groups do not match COMMANDS")
    lines: list[str] = []
    for group, names in COMMAND_GROUPS:
        lines.append(f"[{group}]")
        lines.extend(f"  {name:14} {COMMANDS[name]}" for name in names)
    return "\n".join(lines)


SPINNER_VERBS = {
    "Thinking": ("Thinking", "Pondering", "Reasoning", "Considering"),
    "Writing": ("Writing", "Composing", "Drafting"),
}


def spinner_phase_label(phase: str, now: float) -> str:
    """Display-only rotating verb for thinking/writing; tool phases stay exact."""
    verbs = SPINNER_VERBS.get(phase)
    if verbs:
        return verbs[int(now * 0.8) % len(verbs)]
    return phase


def editor_style(theme: str) -> dict[str, str]:
    palettes = {
        "dark": ("ansicyan", "fg:#8b949e"),
        "light": ("#005f87", "fg:#57606a"),
        "high-contrast": ("bold ansiyellow", "reverse bold"),
        "mono": ("", ""),
        "auto": ("ansicyan", ""),
    }
    prompt, toolbar = palettes[theme]
    rule = "" if theme in {"mono", "high-contrast"} else "fg:#5f6b7a"
    return {"prompt": prompt, "bottom-toolbar": toolbar, "rule": rule}


class Composer:
    def __init__(self, ui: UISettings, workspace: Path):
        self.ui, self.workspace = ui, workspace
        self.draft = ""
        self.stashed = ""
        self.saved_theme = ui.theme
        self.sessions = {}
        self.history = {}
        self.record_views = {}
        self.transcript_logs: dict[str, Any] = {}
        self.record_source: Callable[[str], dict] | None = None
        self.status_source: Callable[[], dict[str, str]] | None = None
        self._stream_updates: dict[str, int] = {}
        self._viewer_app: Any = None
        self._last_viewer_redraw = 0.0
        self.enhanced = not ui.plain and legacy_env_snapshot().get("TERM") != "dumb"
        self._preinput_lock = threading.RLock()
        self._preinput_done = threading.Event()
        self._preinput_thread: threading.Thread | None = None
        self._preinput_result: str | None = None
        self._preinput_error: BaseException | None = None
        self._preinput_eof = False
        self._preinput_cancel_callback: Callable[[], None] | None = None
        self._preinput_app: Any = None
        self._preinput_session: Any = None
        self._preinput_active = False
        self._preinput_run_settled = False
        self._preinput_abort_requested = False
        self._run_active = False
        self._run_started = 0.0
        self._run_phase = "Thinking"
        self._run_elapsed = 0.0
        self._last_preinput_redraw = 0.0
        self._status_ticker: threading.Thread | None = None

    @property
    def supports_preinput(self) -> bool:
        """Only enable concurrent drafting when both streams are real TTYs."""
        if not self.enhanced or self.ui.plain:
            return False
        if not getattr(sys.stdin, "isatty", lambda: False)() or not getattr(
            sys.stdout, "isatty", lambda: False
        )():
            return False
        try:
            return importlib.util.find_spec("prompt_toolkit") is not None
        except (ImportError, ValueError):
            return False

    @property
    def preinput_active(self) -> bool:
        with self._preinput_lock:
            return self._preinput_active

    def start_preinput(
        self, sid: str, model: str = "", *, cancel_callback: Callable[[], None] | None = None
    ) -> bool:
        """Read one next-turn draft off-thread; never submit it to the active run."""
        if not self.supports_preinput:
            return False
        with self._preinput_lock:
            if self._preinput_thread is not None and self._preinput_thread.is_alive():
                return False
            self._preinput_done.clear()
            self._preinput_result = None
            self._preinput_error = None
            self._preinput_eof = False
            self._preinput_cancel_callback = cancel_callback
            self._preinput_app = None
            self._preinput_session = None
            self._preinput_active = True
            self._preinput_run_settled = False
            self._preinput_abort_requested = False
            self._run_active = True
            self._run_started = time.monotonic()
            self._run_phase = "Thinking"
            self._run_elapsed = 0.0

            def collect() -> None:
                try:
                    while True:
                        submitted = self.read(sid, model)
                        if self._preinput_abort_requested:
                            break
                        if self._consume_record_command(sid, submitted):
                            continue
                        self._preinput_result = submitted
                        break
                except EOFError:
                    self._preinput_eof = True
                except BaseException as exc:  # preserve the actual input-thread failure
                    self._preinput_error = exc
                finally:
                    with self._preinput_lock:
                        if self._preinput_abort_requested and self._preinput_session is not None:
                            # The terminal may still deliver buffered input after SIGTERM.
                            # Capture once more when the input owner has actually stopped.
                            with suppress(Exception):
                                final_draft = self._preinput_session.default_buffer.text
                                if final_draft:
                                    self.stashed = final_draft
                        self._preinput_active = False
                        app = self._preinput_app
                        self._preinput_done.set()
                    if app is not None:
                        with suppress(Exception):
                            app.invalidate()

            thread = threading.Thread(
                target=collect, name="lfl-cli-next-turn-draft", daemon=True
            )
            self._preinput_thread = thread
            try:
                thread.start()
            except RuntimeError:
                self._preinput_thread = None
                self._preinput_active = False
                self._preinput_cancel_callback = None
                return False
        return True

    def mark_preinput_run_settled(self) -> None:
        """Update the draft toolbar after the owned run reaches a terminal fact."""
        with self._preinput_lock:
            if self._preinput_thread is None:
                return
            self._preinput_run_settled = True
            if self._run_active:
                self._run_elapsed = max(0.0, time.monotonic() - self._run_started)
                self._run_active = False
            app = self._preinput_app
        if app is not None:
            with suppress(Exception):
                app.invalidate()

    def finish_preinput(self) -> str | None:
        """Return the draft only after the active run has already settled."""
        with self._preinput_lock:
            thread = self._preinput_thread
        if thread is None:
            return None
        self._preinput_done.wait()
        thread.join()
        with self._preinput_lock:
            result = self._preinput_result
            error = self._preinput_error
            eof = self._preinput_eof
            self._preinput_thread = None
            self._preinput_result = None
            self._preinput_error = None
            self._preinput_eof = False
            self._preinput_cancel_callback = None
            self._preinput_app = None
            self._preinput_session = None
            self._preinput_active = False
            self._preinput_run_settled = False
            self._preinput_abort_requested = False
            self._run_active = False
            self._preinput_done.clear()
        if error is not None:
            raise error
        if eof:
            raise EOFError
        return result

    def request_abort_preinput(self) -> None:
        """Non-blockingly close the active prompt and preserve its local draft."""
        with self._preinput_lock:
            thread = self._preinput_thread
            session = self._preinput_session
            app = self._preinput_app
            if thread is None:
                return
            if not thread.is_alive():
                if self._preinput_result:
                    self.stashed = self._preinput_result
                    self._preinput_result = ""
                return
        if session is not None:
            try:
                current = session.default_buffer.text
            except Exception:  # noqa: BLE001 - preserve best-effort draft only
                current = ""
            if current:
                self.stashed = current
        # Narrow Optional[Application] before accessing the exit callback.
        if app is None:
            return
        loop = getattr(app, "loop", None)
        if loop is not None and not loop.is_closed():
            with self._preinput_lock:
                if self._preinput_abort_requested:
                    return
                self._preinput_abort_requested = True
            # Application.exit mutates an asyncio Future; schedule it on its owner loop.
            try:
                loop.call_soon_threadsafe(partial(app.exit, result=""))
            except Exception:  # noqa: BLE001 - allow a later bounded retry
                with self._preinput_lock:
                    self._preinput_abort_requested = False

    def abort_preinput(self, timeout: float = 5.0) -> bool:
        """Close the prompt and wait boundedly for terminal restoration."""
        with self._preinput_lock:
            thread = self._preinput_thread
        if thread is None:
            return True
        deadline = time.monotonic() + max(0.0, timeout)
        while thread.is_alive():
            self.request_abort_preinput()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._preinput_done.wait(min(0.05, remaining))
        thread.join(timeout=0)
        return not thread.is_alive()

    def read(self, sid: str, model: str = "") -> str:
        with saved_terminal():
            return self._read(sid, model)

    def _read(self, sid: str, model: str = "") -> str:
        if not self.enhanced:
            return self._plain_read()
        # Optional import is intentional: installed plain mode remains usable when a
        # terminal dependency is unavailable, with a visible degraded status.
        try:
            from prompt_toolkit import PromptSession
            from prompt_toolkit.history import InMemoryHistory
            from prompt_toolkit.shortcuts import CompleteStyle
            from prompt_toolkit.styles import Style
        except ImportError:
            print("[plain] prompt_toolkit unavailable; use /input multiline or /editor fallback.")
            self.enhanced = False
            return self._plain_read()
        if sid not in self.sessions:
            self.history[sid] = InMemoryHistory()
            self.sessions[sid] = PromptSession(
                history=self.history[sid], completer=self._completer(),
                key_bindings=self._bindings(), multiline=True, enable_history_search=False,
                complete_while_typing=True, complete_style=CompleteStyle.COLUMN,
                mouse_support=False,
                include_default_pygments_style=False, enable_suspend=True,
            )
        session = self.sessions[sid]
        theme_name = self._resolved_theme()
        width, height = shutil.get_terminal_size((80, 24))
        toolbar = None if height < 16 else lambda: self._toolbar(sid, model, width)
        menu_rows = max(0, min(8, height - 12))
        current, self.draft = self.draft, ""
        preinput_thread = threading.current_thread() is self._preinput_thread
        if preinput_thread:
            self._start_status_ticker()
            with self._preinput_lock:
                self._preinput_session = session
                self._preinput_app = session.app
        try:
            with saved_terminal():
                if preinput_thread:
                    # Stream/tool prints are routed above this prompt and cannot corrupt the draft.
                    from prompt_toolkit.patch_stdout import patch_stdout

                    with patch_stdout():
                        return session.prompt(
                            self._prompt_message(), default=current, bottom_toolbar=toolbar,
                            style=Style.from_dict(editor_style(theme_name)),
                            reserve_space_for_menu=menu_rows,
                            color_depth=None,
                        )
                return session.prompt(
                    self._prompt_message(), default=current, bottom_toolbar=toolbar,
                    style=Style.from_dict(editor_style(theme_name)),
                    reserve_space_for_menu=menu_rows,
                    color_depth=None,
                )
        except KeyboardInterrupt:
            self.stashed = session.default_buffer.text or current
            if preinput_thread:
                callback = self._preinput_cancel_callback
                if callback is not None:
                    callback()
            print("[draft stashed] Ctrl+D exits an empty composer; /draft restores.")
            return ""

    def _prompt_message(self) -> Any:
        from prompt_toolkit.formatted_text import FormattedText

        width = shutil.get_terminal_size((80, 24)).columns
        return FormattedText([
            ("class:rule", "─" * max(8, width - 1) + "\n"),
            ("class:prompt", "❯ "),
        ])

    @staticmethod
    def _format_elapsed(seconds: float) -> str:
        if seconds < 60:
            return f"{seconds:.1f}s"
        minutes, rest = divmod(int(seconds), 60)
        return f"{minutes}m{rest:02d}s"

    def _resolved_theme(self) -> str:
        if self.ui.theme != "auto":
            return self.ui.theme
        isatty = bool(getattr(sys.stdout, "isatty", lambda: False)())
        caps = detect_capabilities(legacy_env_snapshot(), isatty=isatty)
        return caps.theme_auto

    def _status_parts(self) -> list[str]:
        source = self.status_source
        if source is None:
            return []
        try:
            facts = source()
        except Exception:  # noqa: BLE001 - display facts must never break input
            return []
        if not isinstance(facts, dict):
            return []
        parts: list[str] = []
        cwd = str(facts.get("cwd") or "")
        branch = str(facts.get("branch") or "")
        if cwd:
            parts.append(cwd)
        if branch:
            parts.append(f"git {branch}")
        for key in ("context", "perm"):
            value = str(facts.get(key) or "")
            if value:
                parts.append(value)
        return parts

    def _toolbar(self, sid: str, model: str, width: int) -> str:
        with self._preinput_lock:
            preinput_active = self._preinput_active
            run_settled = self._preinput_run_settled
            run_active = self._run_active
            started = self._run_started
            phase = self._run_phase
            elapsed = self._run_elapsed
        if preinput_active:
            if run_active and started:
                now = time.monotonic()
                elapsed = max(elapsed, now - started)
                frames = ("·", "✢", "✳", "✶", "✻", "✽")
                frame = frames[int(now * 6) % len(frames)]
                label = spinner_phase_label(phase, now)
                activity = (f"{frame} {safe_text(label)}… {self._format_elapsed(elapsed)}"
                            " · Ctrl+C interrupt")
            else:
                activity = f"✔ run settled · {self._format_elapsed(elapsed)}"
            state = "run settled" if run_settled else "run active"
            queue_hint = ("C-x s queue · /send+Enter alternative"
                          if self.ui.multiline else "Enter queue")
            mode = f"{activity} · NEXT TURN DRAFT · {state} · {queue_hint}"
        else:
            mode = (
                "MULTILINE · C-x s send · /send+Enter alternative"
                if self.ui.multiline
                else "Enter send · C-j newline · / commands · @ files"
            )
        # PTK buffers unresolved multi-key sequences until timeoutlen. Make the
        # leader visibly discoverable without consuming, reinserting, or
        # submitting any of the pending keys.
        session = self.sessions.get(sid)
        processor = getattr(getattr(session, "app", None), "key_processor", None)
        pending = getattr(processor, "key_buffer", ())
        if len(pending) == 1 and str(getattr(pending[0], "key", "")) == "Keys.ControlX":
            mode = "Ctrl+X: waiting for action key · " + mode
        cursor = self.record_views.get(sid)
        if cursor is not None:
            mode += (f" · records +{cursor.new_messages} saved"
                     f" / +{self._stream_updates.get(sid, 0)} streaming updates")
        left = f" {safe_text(sid[:8])} · {mode}"
        right_parts = [
            *self._status_parts(),
            safe_text(model or "model: unreported"),
            self._resolved_theme(),
            "F1 keys",
        ]
        right = " · ".join(part for part in right_parts if part) + " "
        gap = width - len(left) - len(right)
        if gap >= 1:
            return left + " " * gap + right
        return f"{left} · {right}"

    def _plain_read(self) -> str:
        if self.draft:
            # Plain terminals cannot prefill an input buffer. Never silently
            # turn a recovered draft into a submitted message.
            print("[restored draft]\n" + safe_text(self.draft))
            action = input("/send to submit, /discard to discard, or enter replacement text: ")
            if action == "/send":
                draft, self.draft = self.draft, ""
                return draft
            if action == "/discard":
                self.draft = ""
                return ""
            self.stashed, self.draft = self.draft, ""
            return action
        if not self.ui.multiline:
            return input("\n你> ")
        print("[multiline] Enter inserts lines; a single '.' or '/send' sends.")
        print("[multiline] '..' inserts '.', '//send' inserts a literal '/send'.")
        lines = []
        while True:
            line = input("... ")
            if line in {".", "/send"}:
                return "\n".join(lines)
            lines.append("." if line == ".." else "/send" if line == "//send" else line)

    def _completer(self):
        from prompt_toolkit.completion import Completer, Completion

        workspace = self.workspace.resolve()
        order = [name for _, names in COMMAND_GROUPS for name in names]
        group_of = {
            name: group for group, names in COMMAND_GROUPS for name in names
        }

        def fuzzy(needle: str, candidate: str) -> bool:
            if not needle:
                return True
            remaining = iter(candidate.casefold())
            return all(ch in remaining for ch in needle.casefold())

        class LocalCompleter(Completer):
            def get_completions(self, document, complete_event):
                text = document.text_before_cursor
                if text.startswith("/") and " " not in text:
                    for name in order:
                        if name.startswith(text):
                            meta = f"{group_of[name]} · {COMMANDS[name]}"
                            yield Completion(name, start_position=-len(text), display_meta=meta)
                token = text.rsplit(maxsplit=1)[-1] if text.strip() else ""
                if not token.startswith("@"):
                    return
                prefix = token[1:]
                path = Path(prefix).expanduser()
                folder = path if prefix.endswith("/") else path.parent
                root = folder if folder.is_absolute() else workspace / folder
                try:
                    # Completion is a local, bounded *reference* lookup. It neither
                    # reads file bodies nor authorizes access outside the workspace.
                    if not root.resolve().is_relative_to(workspace):
                        return
                    matches = []
                    for entry in itertools.islice(root.iterdir(), 2000):
                        if not entry.resolve().is_relative_to(workspace):
                            continue  # never follow a symlink outside the workspace
                        candidate = str(folder / entry.name)
                        if candidate.startswith("./"):
                            candidate = candidate[2:]
                        if not (candidate.startswith(prefix) or fuzzy(prefix, candidate)):
                            continue
                        is_dir = entry.is_dir()
                        value = "@" + candidate + ("/" if is_dir else "")
                        if is_dir:
                            label = "directory; not attached · preview: dir"
                        else:
                            stat = entry.stat()
                            stamp = time.strftime("%m-%d %H:%M", time.localtime(stat.st_mtime))
                            label = (f"file, {stat.st_size} bytes; not attached"
                                     f" · preview: {stamp}")
                        rank = 0 if candidate.startswith(prefix) else 1
                        matches.append((rank, value, label))
                        if len(matches) >= 50:
                            break
                    for _rank, value, label in sorted(matches):
                        yield Completion(value, start_position=-len(token), display_meta=label)
                except (OSError, ValueError):
                    return

        return LocalCompleter()

    def _bindings(self):
        from prompt_toolkit.key_binding import KeyBindings

        kb = KeyBindings()

        @kb.add("enter")
        def enter(event):
            buffer = event.current_buffer
            if buffer.complete_state:
                state = buffer.complete_state
                current = state.current_completion
                if current is None and state.completions:
                    current = state.completions[0]
                if current is not None and current.text != buffer.text:
                    slash_command = buffer.text.startswith("/") and " " not in buffer.text
                    buffer.apply_completion(current)
                    if not slash_command or self.ui.multiline:
                        return
                else:
                    # The selected completion text is already in the document; drop
                    # only the menu state so submit keeps it instead of reverting.
                    buffer.complete_state = None
            if self.ui.multiline:
                # The IME can consume Ctrl+X before prompt_toolkit ever sees the
                # leader. Never rely solely on a terminal modifier to send a
                # multi-line message: an exact /send line followed by Enter is
                # an explicit, input-method-independent alternative.
                document = buffer.document
                if (
                    document.current_line_before_cursor == "/send"
                    and not document.current_line_after_cursor
                    and document.cursor_position == len(buffer.text)
                    and "\n" in buffer.text
                ):
                    body, _, _ = buffer.text.rpartition("\n")
                    if body.strip():
                        buffer.text = body
                        buffer.validate_and_handle()
                        return
                buffer.insert_text("\n")
            elif buffer.document.current_line_before_cursor.endswith("\\"):
                buffer.delete_before_cursor(1)
                buffer.insert_text("\n")
            else:
                buffer.validate_and_handle()

        @kb.add("escape", "enter")
        def meta_newline(event):
            event.current_buffer.insert_text("\n")

        @kb.add("escape")
        def close(event):
            event.current_buffer.cancel_completion()

        @kb.add("c-x", "?")
        def help_key(event):
            self.draft = event.current_buffer.text
            event.app.exit(result="/keys")

        @kb.add("c-o")
        def expand_last(event):
            self.draft = event.current_buffer.text
            event.app.exit(result="/expand")

        commands = {
            "view.palette": "/palette", "view.sessions": "/sessions", "session.new": "/new",
            "view.model": "/model", "view.tasks": "/tasks", "view.details": "/details",
            "view.keys": "/keys", "view.copy": "/copy", "editor.draft": "/draft",
        }
        for action, keys in (ACTIONS | self.ui.keybindings).items():
            if not keys:
                continue

            def callback(event, action=action):
                if action == "editor.newline":
                    event.current_buffer.insert_text("\n")
                elif action == "editor.submit":
                    event.current_buffer.validate_and_handle()
                elif action == "editor.external":
                    event.current_buffer.open_in_editor()
                else:
                    self.draft = event.current_buffer.text
                    result = (
                        "/browse full" if action == "view.details" and self.preinput_active
                        else commands[action]
                    )
                    event.app.exit(result=result)

            kb.add(*keys)(callback)
        return kb

    def swap_draft(self) -> None:
        self.draft, self.stashed = self.stashed, self.draft

    def _start_status_ticker(self) -> None:
        """Refresh the live spinner only while a run is active (never when idle)."""
        with self._preinput_lock:
            existing = self._status_ticker
            if existing is not None and existing.is_alive():
                return

            def ticker() -> None:
                while True:
                    with self._preinput_lock:
                        if not self._run_active or self._preinput_thread is None:
                            return
                        app = self._preinput_app
                    if app is not None:
                        with suppress(Exception):
                            app.invalidate()
                    time.sleep(0.25)

            thread = threading.Thread(
                target=ticker, name="lfl-cli-status-ticker", daemon=True
            )
            self._status_ticker = thread
            thread.start()

    def note_run_phase(self, phase: str) -> None:
        """Record a display-only run phase (Thinking / tool <name> / Writing)."""
        with self._preinput_lock:
            self._run_phase = phase or "Thinking"
            app = self._preinput_app
        self._invalidate_preinput(app)

    def _invalidate_preinput(self, app: Any, *, force: bool = False) -> None:
        if app is None:
            return
        with self._preinput_lock:
            now = time.monotonic()
            if not force and now - self._last_preinput_redraw < 0.1:
                return
            self._last_preinput_redraw = now
        with suppress(Exception):
            app.invalidate()

    def note_stream_update(self, sid: str) -> None:
        """UI-only observation; never reclassify a stream chunk as a message."""
        self._stream_updates[sid] = self._stream_updates.get(sid, 0) + 1
        app = self._viewer_app
        with self._preinput_lock:
            preinput_app = self._preinput_app
        now = time.monotonic()
        # A 10k-token stream must not create 10k full-screen render jobs.
        if app is not None and now - self._last_viewer_redraw >= 0.1:
            self._last_viewer_redraw = now
            with suppress(Exception):
                app.invalidate()
        if preinput_app is not None:
            self._invalidate_preinput(preinput_app)

    def blocks_for(self, sid: str) -> Any:
        """Return this session's in-memory, display-only transcript block log."""
        from llm_loop.terminal.blocks import TranscriptLog

        log = self.transcript_logs.get(sid)
        if log is None:
            log = self.transcript_logs[sid] = TranscriptLog()
        return log

    def _reload_block_detail(self, sid: str, block: Any) -> str | None:
        source = self.record_source
        if source is None or not block.ref:
            return None
        try:
            raw = source(sid)
        except Exception:  # noqa: BLE001 - display projection only
            return None
        messages = raw.get("messages", []) if isinstance(raw, dict) else []
        for message in messages:
            if (isinstance(message, dict) and message.get("tool_call_id") == block.ref
                    and isinstance(message.get("content"), str)):
                return message["content"]
        return None

    def _print_expanded(self, index: int, total: int, block: Any, detail: str,
                        complete: bool) -> None:
        from llm_loop.terminal.markdown import looks_like_diff, render_diff

        print(safe_text(f"── expand {index}/{total} · {block.kind} · {block.summary} ──"))
        rendered = False
        if looks_like_diff(detail):
            rendered = render_diff(detail, self.ui.width, self.ui.plain)
        if not rendered:
            print(safe_text(detail.rstrip("\n")))
        if not complete:
            print("[display copy truncated; exact content remains in the session record]")

    def expand_blocks(self, sid: str, args: list[str]) -> bool:
        """Print collapsed block detail; display only, never submits a message."""
        log = self.transcript_logs.get(sid)
        if log is None:
            print("No transcript blocks recorded in this shell yet.")
            return True
        try:
            chosen = log.select(args)
        except ValueError as exc:
            print(safe_text(str(exc)))
            return True
        if not chosen:
            print("No collapsed transcript blocks to expand.")
            return True
        total = len(log.blocks)
        for index, block in chosen:
            detail, complete = block.detail, not block.truncated
            if not complete:
                refreshed = self._reload_block_detail(sid, block)
                if refreshed is not None:
                    detail, complete = refreshed, True
            self._print_expanded(index, total, block, detail, complete)
            block.expanded = True
        return True

    def show_records(self, sid: str, args: list[str]) -> str:
        """Read only the active session; model messages and draft stay unchanged."""
        from llm_loop.terminal.records import RecordBrowser

        source = self.record_source
        if source is None:
            return "[records unavailable: no read-only session source]"
        cursor = self.record_views.setdefault(sid, RecordBrowser())
        if args in (["full"], ["fullscreen"]):
            from llm_loop.terminal.fullscreen import open_viewer
            from llm_loop.terminal.records import copy_text

            if self.enhanced and open_viewer(
                lambda: source(sid), cursor,
                live_updates=lambda: self._stream_updates.get(sid, 0),
                on_app=lambda app: setattr(self, "_viewer_app", app),
                copy_text=copy_text,
            ):
                return "[full-screen viewer closed; draft retained]"
            return "[full-screen unavailable: use /browse in this terminal]"
        return cursor.navigate(source(sid), args)

    def _consume_record_command(self, sid: str, text: str) -> bool:
        """Handle local viewer commands while a different run is still active."""
        if not text.startswith(("/browse", "/fullscreen", "/expand")):
            return False
        try:
            tokens = shlex.split(text.strip())
        except ValueError:
            return False
        if not tokens or tokens[0] not in {"/browse", "/fullscreen", "/expand"}:
            return False
        if tokens[0] == "/expand":
            try:
                self.expand_blocks(sid, tokens[1:])
            except (ValueError, OSError, TypeError, IndexError) as exc:
                print(safe_text(f"[expand failed: {type(exc).__name__}]"), flush=True)
            return True
        args = tokens[1:] if tokens[0] == "/browse" else ["full"]
        try:
            print(safe_text(self.show_records(sid, args)), flush=True)
        except (ValueError, OSError, TypeError, IndexError) as exc:
            print(safe_text(f"[record browse failed: {type(exc).__name__}]"), flush=True)
        return True

    def select_command(self) -> str | None:
        """Select a command in the existing input toolkit; never execute it."""
        if not self.enhanced or not sys.stdin.isatty() or not sys.stdout.isatty():
            return None
        try:
            from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
            from prompt_toolkit.shortcuts import radiolist_dialog
        except ImportError:
            return None
        values = [
            (name, f"[{group:<7}] {name:<16} {COMMANDS[name]}")
            for group, names in COMMAND_GROUPS for name in names
        ]
        dialog = radiolist_dialog(
            title="LFL commands",
            text="Arrow keys/Tab choose; Enter selects; Esc cancels. No command is run.",
            values=values,
            ok_text="Insert into draft",
            cancel_text="Cancel",
        )
        keys = KeyBindings()

        @keys.add("escape")
        def dismiss(event):
            event.app.exit(result=None)

        # prompt_toolkit declares Application.key_bindings as optional. Keep
        # any existing dialog bindings, but never pass None to the merger.
        existing_bindings = dialog.key_bindings
        dialog.key_bindings = (
            merge_key_bindings([existing_bindings, keys])
            if existing_bindings is not None else keys
        )
        with saved_terminal():
            result = dialog.run()
        return result if isinstance(result, str) and result in COMMANDS else None


    def external_edit(self) -> None:
        terminal_env = legacy_env_snapshot()
        command = shlex.split(terminal_env.get("VISUAL") or terminal_env.get("EDITOR") or "vi")
        with tempfile.TemporaryDirectory(prefix="lfl-draft-") as folder:
            path = Path(folder) / "draft.txt"
            path.write_text(self.draft, encoding="utf-8")
            try:
                subprocess.run([*command, str(path)], check=True)
            except subprocess.CalledProcessError as exc:
                raise ValueError(f"External editor exited {exc.returncode}; draft unchanged") from exc
            except OSError as exc:
                raise ValueError(
                    f"Cannot start external editor {command[0]!r}; draft unchanged"
                ) from exc
            with path.open(encoding="utf-8", newline="") as edited:
                self.draft = edited.read()
