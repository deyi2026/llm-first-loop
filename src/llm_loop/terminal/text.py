"""Shared inert terminal text escape, without a presentation/Markdown cycle."""
from __future__ import annotations

import re
import sys
from typing import Any

# Do not interpret untrusted OSC/DCS/CSI, even across streamed token boundaries.
# Preserve newlines and tabs; exact source remains in session/event storage.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def safe_text(value: object) -> str:
    return _CONTROL.sub(lambda m: f"\\x{ord(m[0]):02x}", str(value))


def _prompt_stdout_proxy(stream: Any) -> bool:
    """True when prompt_toolkit's patch_stdout StdoutProxy owns this stream.

    StdoutProxy is installed only while the inline next-turn prompt is live;
    it flushes text in newline-terminated batches so its renderer can redraw
    the prompt without losing what was printed above it. ``patch_stdout()``
    replaces both ``sys.stdout`` and ``sys.stderr`` with the same proxy, so a
    fragment written to ``sys.stderr`` is recognized here as well.
    """
    module = sys.modules.get("prompt_toolkit.patch_stdout")
    proxy_cls = getattr(module, "StdoutProxy", None) if module is not None else None
    return proxy_cls is not None and isinstance(stream, proxy_cls)


def write_stream_fragment(text: str, *, file: Any = None) -> None:
    """Write a streamed fragment that may not end in a newline.

    A mid-line cursor is unsafe under prompt_toolkit's patch_stdout: the next
    prompt redraw moves back to the start of the prompt's top row and erases
    from there, dropping text that shares that row. StdoutProxy already
    buffers until the next newline (the boundary its renderer needs), so a
    forced flush of an incomplete line must not bypass that buffer.
    """
    if not text:
        return
    target = sys.stdout if file is None else file
    target.write(text)
    if not _prompt_stdout_proxy(target):
        target.flush()


def end_stream_fragment(*, file: Any = None) -> None:
    """Emit the end-of-stream line boundary and flush the target stream.

    ``write_stream_fragment`` intentionally leaves an unterminated line in a
    StdoutProxy's line buffer; end-of-answer handling must not depend on a
    later ``print()`` (or stream close) to release it. Writing the newline
    through the same stream both emits the boundary and moves the buffered
    tail out of StdoutProxy's line buffer; the explicit flush also covers
    plain streams.
    """
    target = sys.stdout if file is None else file
    target.write("\n")
    target.flush()
