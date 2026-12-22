"""Terminal capability negotiation for the enhanced CLI display layer.

Negotiation is deliberately passive: it reads environment variables and TTY
facts only. It never sends terminal queries, never mutates terminal state and
never changes the plain/JSON/JSONL output contracts. Unknown capabilities stay
unknown/conservative and callers fall back to their existing behaviour.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from llm_loop.runtime.resolver import legacy_env_snapshot
from llm_loop.terminal.text import safe_text

COLOR_RANK = {"none": 0, "16": 1, "256": 2, "truecolor": 3}

TRUE_COLOR_PROGRAMS = {"iterm.app", "wezterm", "vscode", "ghostty", "kitty", "warpterminal"}
HYPERLINK_PROGRAMS = {"iterm.app", "wezterm", "vscode", "ghostty", "kitty"}
HYPERLINK_TERMS = {"xterm-kitty", "xterm-ghostty", "wezterm", "alacritty", "foot", "contour"}
ITERM_PROGRAMS = {"iterm.app"}
KITTY_TERMS = {"xterm-kitty"}


@dataclass(frozen=True)
class TerminalCapabilities:
    tty: bool = True
    term: str = ""
    no_color: bool = False
    dumb: bool = False
    color: str = "16"
    dark: bool | None = None
    hyperlinks: bool = False
    osc52: bool = False
    images: str = "none"
    width: int = 100
    height: int = 24

    @property
    def color_system(self) -> Literal["standard", "256", "truecolor"] | None:
        """Rich Console color_system value; None disables color."""
        if self.no_color or self.dumb or self.color == "none":
            return None
        palette: dict[str, Literal["standard", "256", "truecolor"]] = {
            "truecolor": "truecolor", "256": "256", "16": "standard",
        }
        return palette.get(self.color)

    @property
    def theme_auto(self) -> str:
        """Resolved auto theme: dark/light when the environment tells us, else auto."""
        if self.dark is True:
            return "dark"
        if self.dark is False:
            return "light"
        return "auto"


def _flag(env: Mapping[str, Any], name: str) -> bool:
    value = env.get(name)
    if value is None:
        return False
    return str(value).strip() not in {"", "0", "false", "False"}


def _background(env: Mapping[str, Any]) -> bool | None:
    """Parse COLORFGBG ("fg;bg") into a dark/light hint; never guesses."""
    raw = str(env.get("COLORFGBG", "") or "").strip()
    if not raw:
        return None
    parts = raw.split(";")
    tail = parts[-1].strip()
    if not tail.isdigit():
        return None
    code = int(tail)
    if code in {0, 1, 2, 3, 4, 5, 6, 8}:
        return True
    if code in {7, 9, 10, 11, 12, 13, 14, 15}:
        return False
    return None


def detect_capabilities(
    env: Mapping[str, Any] | None = None,
    *,
    isatty: bool = True,
    size: tuple[int, int] | None = None,
) -> TerminalCapabilities:
    """Classify display capabilities without sending terminal queries."""
    source: Mapping[str, Any] = legacy_env_snapshot() if env is None else env
    term = str(source.get("TERM", "") or "")
    term_lower = term.lower()
    dumb = term_lower == "dumb"
    tty = bool(isatty) and not dumb
    no_color = _flag(source, "NO_COLOR")
    program = str(source.get("TERM_PROGRAM", "") or "").lower()
    colorterm = str(source.get("COLORTERM", "") or "").lower()
    force_color = _flag(source, "FORCE_COLOR")
    if dumb:
        color = "none"
    elif colorterm in {"truecolor", "24bit"} or program in TRUE_COLOR_PROGRAMS:
        color = "truecolor"
    elif "256color" in term_lower:
        color = "256"
    elif force_color:
        color = "16"
    else:
        color = "16"
    if not tty:
        color = "none"
    osc52 = tty and (
        program in HYPERLINK_PROGRAMS or term_lower in HYPERLINK_TERMS
        or bool(source.get("TMUX")) or bool(source.get("STY"))
    )
    if term_lower.startswith(("screen", "tmux")):
        # tmux/screen forward OSC 8 only when configured; be conservative.
        hyperlinks = False
    else:
        hyperlinks = tty and (program in HYPERLINK_PROGRAMS or term_lower in HYPERLINK_TERMS)
    if _flag(source, "KITTY_WINDOW_ID") or term_lower in KITTY_TERMS:
        images = "kitty"
    elif program in ITERM_PROGRAMS or str(source.get("LC_TERMINAL", "")).lower() == "iterm2":
        images = "iterm2"
    elif term_lower in {"xterm-sixel", "mlterm"} or _flag(source, "SIXEL_SUPPORT"):
        images = "sixel"
    else:
        images = "none"
    width, height = size or (100, 24)
    return TerminalCapabilities(
        tty=tty, term=term, no_color=no_color, dumb=dumb, color=color,
        dark=_background(source), hyperlinks=hyperlinks, osc52=osc52,
        images=images, width=max(20, int(width)), height=max(1, int(height)),
    )


def hyperlink(text: str, url: str, caps: TerminalCapabilities | None = None) -> str:
    """Return an OSC 8 link only when the negotiated terminal supports it."""
    caps = caps or detect_capabilities()
    label = safe_text(text)
    if not caps.hyperlinks or not url or caps.no_color:
        return label
    safe_url = "".join(ch for ch in url if ch >= " " and ch != "\x7f")
    return f"\x1b]8;;{safe_url}\x1b\\{label}\x1b]8;;\x1b\\"


def osc52_sequence(text: str) -> str:
    """Base64 OSC 52 clipboard write; caller must check caps.osc52 first."""
    import base64

    payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return f"\x1b]52;c;{payload}\x07"


def capability_summary(caps: TerminalCapabilities) -> str:
    """One-line factual summary for /status; unknown values are printed as such."""
    dark = "unknown" if caps.dark is None else ("dark" if caps.dark else "light")
    return (
        f"tty={'yes' if caps.tty else 'no'} term={caps.term or 'unset'} "
        f"color={caps.color} background={dark} links={'yes' if caps.hyperlinks else 'no'} "
        f"osc52={'yes' if caps.osc52 else 'no'} images={caps.images}"
    )
