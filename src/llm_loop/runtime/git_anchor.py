"""Root-owned self-contained git 2.98 binary anchor.

macOS hosts install git 2.98 outside the user-writable Homebrew/user trees at
``/usr/local/lfl-git-2.98``.  Runtime and host-adjacent tooling resolve git
through ``PATH``; this helper prepends that root-owned ``bin`` directory only
when the wrapper exists and is owned by root and not group/other writable.
Hosts without that install (e.g. Linux CI) get their PATH unchanged.
"""
from __future__ import annotations

import os
from pathlib import Path

GIT_ANCHOR_BIN_DIR = "/usr/local/lfl-git-2.98/bin"
_GIT_ANCHOR_EXE = Path(GIT_ANCHOR_BIN_DIR) / "git"


def git_anchor_bin_dir() -> str | None:
    """Return the root-owned anchor bin dir, or None when absent/untrusted."""
    try:
        st = _GIT_ANCHOR_EXE.stat()
    except OSError:
        return None
    if not _GIT_ANCHOR_EXE.is_file() or st.st_uid != 0 or (st.st_mode & 0o022):
        return None
    return GIT_ANCHOR_BIN_DIR


def with_git_anchor(path_value: str | None) -> str:
    """Prepend the trusted git anchor bin dir to a PATH value (idempotent)."""
    anchor = git_anchor_bin_dir()
    parts = [p for p in (path_value or "").split(os.pathsep) if p]
    if anchor is None:
        return os.pathsep.join(parts)
    if parts and parts[0] == anchor:
        return os.pathsep.join(parts)
    return os.pathsep.join([anchor, *parts])


def with_git_anchor_shell(command: str) -> str:
    """Restore anchor precedence inside a login-shell command string.

    macOS ``/bin/bash -lc`` sources ``/etc/profile``; its ``path_helper``
    rebuilds PATH in ``/etc/paths`` order and pushes the anchor behind
    ``/usr/bin``.  Prefixing this statement to the command re-establishes
    anchor priority after profile processing.  Hosts without the anchor get
    the command unchanged.
    """
    anchor = git_anchor_bin_dir()
    if anchor is None:
        return command
    return f'export PATH="{anchor}:$PATH"; {command}'
