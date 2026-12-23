"""Markdown rendering is a display projection; exact content stays in session/export."""
from __future__ import annotations

import re
import sys
from typing import Any

from llm_loop.runtime.resolver import legacy_env_snapshot
from llm_loop.terminal.capabilities import detect_capabilities
from llm_loop.terminal.text import safe_text, write_stream_fragment

_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _no_color() -> bool:
    return bool(legacy_env_snapshot().get("NO_COLOR"))


def _console_caps(file: Any) -> Any:
    isatty = bool(getattr(file, "isatty", lambda: False)())
    return detect_capabilities(legacy_env_snapshot(), isatty=isatty)


def _syntax_console(width: int, *, file: Any, no_color: bool) -> Any:
    from rich.console import Console

    caps = _console_caps(file)
    disabled = bool(no_color or caps.no_color or caps.dumb)
    return Console(
        file=file, width=max(20, width), markup=False, no_color=disabled,
        color_system=(None if disabled else caps.color_system),
        highlight=False, emoji=False, soft_wrap=True,
    )


def looks_like_diff(text: str) -> bool:
    """Cheap structural check for a real unified diff (never fabricates one)."""
    lines = text.splitlines()[:80]
    if any(line.startswith("diff --git ") for line in lines):
        return True
    return (any(line.startswith("@@ ") for line in lines)
            and any(line.startswith(("--- ", "+++ ")) for line in lines))


def diff_summary(text: str) -> tuple[int, int, int, int]:
    """Return (files, hunks, added, removed) counts for a unified diff."""
    files = hunks = added = removed = 0
    for line in text.splitlines():
        if line.startswith("diff --git "):
            files += 1
        elif line.startswith("@@"):
            hunks += 1
        elif line.startswith("+") and not line.startswith("+++ "):
            added += 1
        elif line.startswith("-") and not line.startswith("--- "):
            removed += 1
    if not files and looks_like_diff(text):
        files = 1
    return files, hunks, added, removed


def render_diff(text: str, width: int = 100, plain: bool = False, file: Any = None) -> bool:
    """Structured unified-diff view: stats header, hunk headers, gutters, +/- color.

    Returns False when the target is not an enhanced TTY so callers print raw text.
    """
    target = file if file is not None else sys.stdout
    if plain or not getattr(target, "isatty", lambda: False)():
        return False
    try:
        from rich.console import Console  # noqa: F401 - availability check
        from rich.text import Text
    except ImportError:
        return False
    console = _syntax_console(width, file=target, no_color=_no_color())
    files, hunks, added, removed = diff_summary(text)
    console.print(Text(
        f"diff · {files or 1} file(s) · +{added} −{removed} · {hunks} hunk(s)", style="bold",
    ))
    old_no = new_no = 0
    in_hunk = False
    for raw in safe_text(text).splitlines():
        if raw.startswith("diff --git "):
            in_hunk = False
            console.print(Text(raw, style="bold"))
            continue
        if raw.startswith("@@"):
            match = _HUNK_HEADER.match(raw)
            in_hunk = match is not None
            if match:
                old_no, new_no = int(match.group(1)), int(match.group(2))
            console.print(Text(raw, style="cyan"))
            continue
        if in_hunk:
            if raw.startswith("+"):
                line = Text()
                line.append(f"{'':>5} {new_no:>5} │ ", style="dim")
                line.append(raw, style="green")
                console.print(line)
                new_no += 1
                continue
            if raw.startswith("-"):
                line = Text()
                line.append(f"{old_no:>5} {'':>5} │ ", style="dim")
                line.append(raw, style="red")
                console.print(line)
                old_no += 1
                continue
            if raw.startswith(" ") or raw == "":
                line = Text()
                line.append(f"{old_no:>5} {new_no:>5} │ ", style="dim")
                line.append(raw)
                console.print(line)
                old_no, new_no = old_no + 1, new_no + 1
                continue
        console.print(Text(raw, style="bold" if raw.startswith(("--- ", "+++ ")) else ""))
    return True


def render_code_block(code: str, language: str = "", width: int = 100,
                      plain: bool = False, file: Any = None) -> bool:
    """Render a fenced block with syntax colors or a structured diff.

    Returns False when nothing enhanced was printed (caller keeps the raw text).
    """
    target = file if file is not None else sys.stdout
    if plain or not code.strip():
        return False
    if _no_color() or not getattr(target, "isatty", lambda: False)():
        return False
    lang = language.strip().split()[0].lower() if language.strip() else ""
    if (lang in {"diff", "patch"} and looks_like_diff(code)
            and render_diff(code, width, plain=plain, file=target)):
        return True
    if not lang:
        return False
    try:
        from pygments.lexers import get_lexer_by_name
        from pygments.util import ClassNotFound
        from rich.console import Console  # noqa: F401 - availability check
        from rich.syntax import Syntax
    except ImportError:
        return False
    try:
        get_lexer_by_name(lang)
    except ClassNotFound:
        return False
    try:
        console = _syntax_console(width, file=target, no_color=False)
        console.print(Syntax(
            safe_text(code), lang, theme="ansi_dark", line_numbers=False,
            word_wrap=False, background_color="default", padding=0,
        ))
    except Exception:  # noqa: BLE001 - display fallback must not break the run
        return False
    return True


def _render_markdown_chunk(console: Any, chunk: str) -> None:
    from rich.markdown import Markdown

    if chunk.strip():
        console.print(Markdown(chunk))


def render_markdown(text: str, width: int = 100, plain: bool = False) -> None:
    if plain or not getattr(sys.stdout, "isatty", lambda: False)():
        print(safe_text(text))
        return
    try:
        from rich.console import Console
        from rich.markdown import Markdown  # noqa: F401 - availability check
    except ImportError:
        print(safe_text(text))
        return
    source = safe_text(text)
    caps = _console_caps(sys.stdout)
    disabled = bool(_no_color() or caps.no_color or caps.dumb)
    console = Console(
        width=min(width, Console().width), markup=False, no_color=disabled,
        color_system=(None if disabled else caps.color_system),
    )
    lines = source.splitlines(keepends=True)
    chunk: list[str] = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped.startswith(("```", "~~~")):
            chunk.append(lines[index])
            index += 1
            continue
        _render_markdown_chunk(console, "".join(chunk))
        chunk = []
        opening = lines[index]
        fence = stripped[:3]
        info = stripped[3:].strip().split()
        lang = info[0] if info else ""
        index += 1
        body: list[str] = []
        closing = ""
        while index < len(lines):
            candidate = lines[index].strip()
            if candidate.startswith(fence) and candidate.strip(fence[0]) == "":
                closing = lines[index]
                index += 1
                break
            body.append(lines[index])
            index += 1
        code = "".join(body)
        rendered = bool(closing) and render_code_block(
            code, lang, width, plain=False, file=sys.stdout,
        )
        if not rendered:
            # Unknown language / NO_COLOR / unclosed fence: keep the original
            # fenced text literal (opening marker + body + closing marker).
            sys.stdout.write(opening)
            sys.stdout.write(code)
            if closing:
                sys.stdout.write(closing)
    _render_markdown_chunk(console, "".join(chunk))


class IncrementalMarkdown:
    """TTY-only projection of completed blocks; raw deltas stay authoritative.

    Only the CLI input owner calls these methods. Never start a competing Rich
    Live loop or redraw scrollback behind prompt_toolkit's input compositor.
    Incomplete blocks fall back to raw text after a bounded idle interval;
    already printed bytes are never replayed just to add formatting.
    """

    BLOCK_LIMIT = 8192
    IDLE_SECONDS = 0.15

    def __init__(self, width: int = 100):
        import time

        self.width = width
        self._lines: list[str] = []
        self._partial = ""
        self._fence: str | None = None
        self._fence_lang = ""
        self._fence_lines: list[str] = []
        self._fence_raw = False
        self._raw_paragraph = False
        self._pending_since: float | None = None
        self._clock = time.monotonic

    @staticmethod
    def _raw(text: str) -> None:
        if text:
            write_stream_fragment(safe_text(text))

    def _rich(self, text: str) -> None:
        if text:
            try:
                render_markdown(text, width=self.width)
            except Exception:  # noqa: BLE001 - display must not break the owned run
                self._raw(text)

    def _flush_stable(self) -> None:
        if self._lines:
            self._rich("".join(self._lines))
            self._lines.clear()
        self._pending_since = None

    def _open_fence(self, stripped: str) -> None:
        self._fence = stripped[:3]
        info = stripped[3:].strip().split()
        self._fence_lang = info[0] if info else ""
        self._fence_lines = []
        self._fence_raw = False

    def _flush_fence(self, closing: str | None = None) -> None:
        code = "".join(self._fence_lines)
        lang = self._fence_lang
        self._fence_lines = []
        rendered = False
        if not self._fence_raw and code.strip():
            try:
                rendered = render_code_block(code, lang, self.width)
            except Exception:  # noqa: BLE001 - display fallback only
                rendered = False
        if not rendered:
            self._raw(code)
            if closing is not None:
                self._raw(closing)
        self._fence_raw = False
        self._fence_lang = ""

    def _take_line(self, line: str) -> None:
        stripped = line.strip()
        if self._fence is not None:
            closing = stripped.startswith(self._fence) and stripped.strip(self._fence[0]) == ""
            if closing:
                if self._fence_raw:
                    self._raw(line)
                else:
                    self._flush_fence(line)
                self._fence = None
                self._fence_lang = ""
                self._fence_raw = False
                self._pending_since = None
                return
            if self._fence_raw:
                self._raw(line)
                return
            self._fence_lines.append(line)
            if sum(map(len, self._fence_lines)) > self.BLOCK_LIMIT:
                self._flush_partial()
            return
        if self._raw_paragraph:
            self._raw(line)
            if stripped.startswith(("```", "~~~")):
                # A fenced block can immediately follow a paragraph that was
                # emitted raw to meet the latency budget (without a blank line).
                self._open_fence(stripped)
                self._raw_paragraph = False
                self._pending_since = None
            elif not stripped:
                self._raw_paragraph = False
                self._pending_since = None
            return
        if stripped.startswith(("```", "~~~")):
            self._flush_stable()
            self._open_fence(stripped)
            self._raw(line)
            return
        if line.lstrip().startswith("# ") or line.lstrip().startswith("## "):
            self._flush_stable()
            self._rich(line)
            return
        self._lines.append(line)
        if not stripped:
            self._flush_stable()

    def feed(self, fragment: str) -> None:
        if not fragment:
            return
        if self._pending_since is None:
            self._pending_since = self._clock()
        self._partial += fragment
        while "\n" in self._partial:
            current, self._partial = self._partial.split("\n", 1)
            self._take_line(current + "\n")
        # Completing a heading/paragraph may reset its timer while a following
        # partial line is already present in this same provider delta.
        if (self._partial or self._lines or self._fence_lines) and self._pending_since is None:
            self._pending_since = self._clock()
        if len(self._partial) + sum(map(len, self._lines)) > self.BLOCK_LIMIT:
            self._flush_partial()
        else:
            self.flush_due()

    def _flush_partial(self) -> None:
        if self._fence is not None and self._fence_lines:
            self._raw("".join(self._fence_lines))
            self._fence_lines = []
            self._fence_raw = True
        if self._lines:
            self._raw("".join(self._lines))
            self._lines.clear()
        if self._partial:
            self._raw(self._partial)
            self._partial = ""
        self._raw_paragraph = self._fence is None
        self._pending_since = None

    def flush_before_status(self) -> None:
        """Preserve visible event order before emitting a tool status to stderr."""
        if self._partial or self._lines or self._fence_lines:
            self._flush_partial()

    def flush_due(self) -> None:
        if (self._pending_since is not None
                and self._clock() - self._pending_since >= self.IDLE_SECONDS):
            self._flush_partial()

    def finish(self) -> None:
        if self._fence is not None or self._raw_paragraph:
            # A truncated stream may end inside an unclosed fence before any idle
            # flush fires: finish() must emit buffered fence lines before clearing.
            if self._fence_lines:
                self._raw("".join(self._fence_lines))
                self._fence_lines = []
            self._flush_partial()
        else:
            self._lines.append(self._partial)
            self._partial = ""
            self._flush_stable()
        self._raw_paragraph = False
        self._fence = None
        self._fence_lang = ""
        self._fence_lines = []
        self._fence_raw = False
