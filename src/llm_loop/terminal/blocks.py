"""Display-only transcript blocks: persistent summaries and expandable detail.

The block log is a per-process, per-session projection for the interactive CLI.
It is never model input, never exported and never persisted; the persisted
session record remains the authoritative source for every expanded detail.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from llm_loop.terminal.text import safe_text

PREVIEW_LINES = 3
MAX_BLOCKS = 200
MAX_STORED_DETAIL = 64_000


@dataclass
class TranscriptBlock:
    kind: str
    summary: str
    detail: str = ""
    ref: str = ""
    chars: int = 0
    lines: int = 0
    preview: list[str] = field(default_factory=list)
    hint: str = ""
    expanded: bool = False
    truncated: bool = False


def build_block(kind: str, summary: str, detail: str, *, ref: str = "",
                width: int = 100, chars: int | None = None) -> TranscriptBlock:
    """Build a bounded display block; preview lines are already inert text."""
    raw_lines = detail.splitlines()
    preview: list[str] = []
    clipped = False
    for line in raw_lines[:PREVIEW_LINES]:
        visible = safe_text(line)
        if len(visible) > width:
            visible = visible[:max(1, width - 1)] + "…"
            clipped = True
        preview.append(visible)
    hidden = len(raw_lines) - len(preview)
    if hidden > 0:
        hint = f"… +{hidden} lines (Ctrl+O to expand)"
    elif clipped:
        hint = "… (Ctrl+O to expand)"
    else:
        hint = ""
    truncated = len(detail) > MAX_STORED_DETAIL
    return TranscriptBlock(
        kind=kind, summary=summary, detail=detail[:MAX_STORED_DETAIL], ref=ref,
        chars=chars if chars is not None else len(detail), lines=len(raw_lines),
        preview=preview, hint=hint, truncated=truncated,
    )


class TranscriptLog:
    """Bounded in-memory block list with a latest-collapsed expansion cursor."""

    def __init__(self, limit: int = MAX_BLOCKS):
        self.blocks: list[TranscriptBlock] = []
        self.limit = limit

    def add(self, block: TranscriptBlock) -> int:
        self.blocks.append(block)
        if len(self.blocks) > self.limit:
            del self.blocks[:len(self.blocks) - self.limit]
        return len(self.blocks)

    def select(self, args: list[str]) -> list[tuple[int, TranscriptBlock]]:
        """Resolve /expand [INDEX|all] to (1-based index, block) pairs."""
        if not args:
            pending = [
                (index, block) for index, block in enumerate(self.blocks, 1)
                if block.hint and block.detail and not block.expanded
            ]
            return pending[-1:]
        if args == ["all"]:
            return [
                (index, block) for index, block in enumerate(self.blocks, 1)
                if block.detail and not block.expanded
            ]
        if len(args) == 1 and args[0].isdigit():
            index = int(args[0])
            if not 1 <= index <= len(self.blocks):
                raise ValueError(f"/expand block index outside 1..{len(self.blocks)}")
            block = self.blocks[index - 1]
            if not block.detail and not block.ref:
                raise ValueError(f"Block {index} has no expandable detail")
            return [(index, block)]
        raise ValueError("/expand [INDEX|all]")
