"""Enhanced-TTY welcome summary shared by the interactive CLI.

Display-only: session id, model label and workspace are facts the shell already
holds; nothing here changes session state, model policy or permissions.
Plain, piped and dumb terminals keep the historical one-line opening contract.
"""
from __future__ import annotations

import shutil
import sys
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as distribution_version
from typing import Any

from llm_loop.runtime.resolver import legacy_env_snapshot
from llm_loop.terminal.capabilities import detect_capabilities


def cli_version() -> str:
    try:
        return distribution_version("llm-first-loop")
    except PackageNotFoundError:
        return ""


def welcome_plain(session_id: str) -> str:
    return f"LFL · session {session_id} · /help · /keys · /exit"


def _welcome_columns(session_id: str, model: str, workspace: Any,
                     theme: str) -> tuple[list[str], list[str]]:
    left = [
        "Welcome back!",
        "",
        f"session    {session_id}",
        f"model      {model or 'unreported'}",
        f"cwd        {workspace}",
        f"theme      {theme}",
    ]
    right = [
        "Tips for getting started",
        "",
        "/help      commands and keys",
        "/status    session, model and workspace",
        "@path      file reference completion",
        "Tab        complete command or path",
        "F1         keyboard and focus help",
    ]
    return left, right


def print_welcome(ui: Any, *, session_id: str, model: str, workspace: Any) -> None:
    """Print the opening summary once; enhanced TTY only, never mutates state."""
    caps = detect_capabilities(
        legacy_env_snapshot(), isatty=sys.stdout.isatty(),
        size=shutil.get_terminal_size((100, 24)),
    )
    plain = bool(getattr(ui, "plain", False)) or not sys.stdout.isatty() or caps.dumb
    if plain:
        print(welcome_plain(session_id))
        return
    try:
        width = min(int(getattr(ui, "width", 100)), shutil.get_terminal_size((100, 24)).columns)
        theme = str(getattr(ui, "theme", "auto"))
        if theme == "auto":
            theme = caps.theme_auto
        left, right = _welcome_columns(session_id, model, workspace, theme)
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text
    except Exception:  # noqa: BLE001 - display fallback must never block the shell
        print(welcome_plain(session_id))
        return
    no_color = caps.no_color
    console = Console(
        width=max(44, width), markup=False, no_color=no_color,
        color_system=(None if no_color or caps.dumb else caps.color_system),
        highlight=False,
    )
    version = cli_version()
    title = "LFL CLI" + (f" v{version}" if version else "")
    if width >= 84:
        grid = Table.grid(expand=True, padding=(0, 2))
        grid.add_column(ratio=11, overflow="fold")
        grid.add_column(ratio=9, overflow="fold")
        left_text, right_text = Text("\n".join(left)), Text("\n".join(right))
        left_text.stylize("bold", 0, len(left[0]))
        right_text.stylize("bold", 0, len(right[0]))
        grid.add_row(left_text, right_text)
        content: Any = grid
    else:
        content = Text("\n".join(left))
        content.stylize("bold", 0, len(left[0]))
    console.print(Panel(
        content, title=title, title_align="left", padding=(0, 1),
        border_style="none" if no_color else "cyan",
    ))
