"""Read-only status facts for the CLI footer; unknown facts are never guessed."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

_BRANCH_CACHE: dict[str, tuple[float, str | None]] = {}
_BRANCH_TTL = 5.0


def git_branch(workspace: Path | str, *, timeout: float = 0.5) -> str | None:
    """Return the current branch (or detached short SHA); None when unavailable."""
    key = str(Path(workspace).resolve())
    now = time.monotonic()
    cached = _BRANCH_CACHE.get(key)
    if cached is not None and now - cached[0] < _BRANCH_TTL:
        return cached[1]
    branch: str | None = None
    try:
        head = subprocess.run(
            ["git", "-C", key, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
        name = (head.stdout or "").strip()
        if head.returncode == 0 and name:
            if name != "HEAD":
                branch = name
            else:
                short = subprocess.run(
                    ["git", "-C", key, "rev-parse", "--short", "HEAD"],
                    capture_output=True, text=True, timeout=timeout, check=False,
                )
                branch = f"HEAD@{(short.stdout or '').strip()}" if short.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        branch = None
    _BRANCH_CACHE[key] = (now, branch)
    return branch


def _context_percent(engine: Any) -> int | None:
    """Latest provider-reported context ratio; None when the runtime has no fact."""
    try:
        state = engine._run_state()
        usage = getattr(state, "last_request_usage", None)
        if isinstance(usage, dict):
            ratio = usage.get("context_used_ratio")
            if isinstance(ratio, (int, float)) and ratio >= 0:
                return int(round(float(ratio) * 100))
    except Exception:  # noqa: BLE001 - status display must not break the shell
        return None
    return None


def _permission_mode(engine: Any) -> str:
    """Factual approval/EXEC_MODE label for this CLI session, never a guessed mode."""
    try:
        registry = getattr(engine, "registry", None)
        exec_mode = str(getattr(registry, "exec_mode", "") or "").strip()
        has_approval = getattr(registry, "_approval_callback", None) is not None
    except Exception:  # noqa: BLE001
        exec_mode, has_approval = "", False
    level = exec_mode or "default"
    return f"{level}/ask" if has_approval else f"{level}/no-approval"


def collect_status(engine: Any, workspace: Path | str) -> dict[str, str]:
    """Collect footer facts; each field is a fact or an explicit unknown label."""
    cwd = Path(workspace)
    branch = git_branch(cwd)
    percent = _context_percent(engine)
    return {
        "cwd": cwd.name or str(cwd),
        "full_cwd": str(cwd),
        "branch": branch or "",
        "context": f"ctx {percent}%" if percent is not None else "ctx n/a",
        "perm": f"perm {_permission_mode(engine)}",
    }


def status_summary(engine: Any, workspace: Path | str, caps: Any = None) -> list[str]:
    """Multi-line /status additions shared with the footer facts."""
    from llm_loop.terminal.capabilities import capability_summary

    facts = collect_status(engine, workspace)
    lines = [
        f"  cwd        {facts['full_cwd']}",
        f"  git        {facts['branch'] or 'not a git worktree'}",
        f"  context    {facts['context']}",
        f"  permission {facts['perm']}",
    ]
    if caps is not None:
        lines.append(f"  terminal   {capability_summary(caps)}")
    return lines
