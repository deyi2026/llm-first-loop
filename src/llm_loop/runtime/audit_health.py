"""Bounded write probes for trusted runtime audit paths, never a permission grant."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any


def _failure(stage: str, exc: OSError) -> dict[str, Any]:
    return {"ok": False, "stage": stage, "errno": exc.errno,
            "error_type": type(exc).__name__}


def _probe_trace(audit: Path) -> dict[str, Any]:
    # Existing log may have a different ACL from its directory. Opening for
    # append without writing leaves its contents and mtime unchanged.
    try:
        try:
            fd = os.open(audit / "action_trace.jsonl", os.O_WRONLY | os.O_APPEND)
        except FileNotFoundError:
            with tempfile.TemporaryFile(dir=audit) as probe:
                probe.write(b"probe")
                probe.flush()
        else:
            os.close(fd)
    except OSError as exc:
        return _failure("action_trace_append", exc)
    return {"ok": True}


def probe_audit_write(audit_dir: str | Path, *, tool_root: str | Path | None = None) -> dict[str, Any]:
    """Test actual atomic receipt writes and report best-effort trace separately.

    The caller must be the runtime/managed worker itself. A successful probe in
    another process is not evidence of this process's sandbox permissions.
    """
    audit = Path(audit_dir)
    root = Path(tool_root) if tool_root is not None else audit / "tool_execution"
    stage = "tool_execution_mkdir"
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".audit-health-", dir=root) as directory:
            stage = "tool_execution_atomic_write"
            temp = Path(directory) / "receipt.tmp"
            final = Path(directory) / "receipt.json"
            temp.write_bytes(b"{}")
            temp.replace(final)
            final.unlink()
            stage = "tool_execution_cleanup"
    except OSError as exc:
        return _failure(stage, exc)
    # Observational trace is deliberately not a hard gate; the exact tool
    # receipt is. Do not promote a fail-open telemetry stream into authority.
    trace = _probe_trace(audit)
    return {"ok": True, "stage": "complete", **({"trace": trace} if not trace["ok"] else {})}


def audit_failure_detail(probe: dict[str, Any]) -> str:
    return (f"audit_write_unavailable stage={probe.get('stage')} "
            f"errno={probe.get('errno')} error={probe.get('error_type')}; "
            "restore trusted runtime audit access before retrying")
