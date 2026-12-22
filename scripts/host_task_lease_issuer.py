#!/usr/bin/env python3
"""Offline operator-only Task Capability issuer for the separated Host UID.

Never expose as an LFL model tool, Web route, daemon or arbitrary signing API.
Production execution requires root-owned installed code, dedicated UID462,
Python -I -S and an issuer-owned 0600 Owner-reviewed approval file.
The premerge Host signing key/domain is never read or reused.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeGuard

_ISSUER_UID = 462
_BASE = Path("/Library/LFL-TaskHostIssuer/task-authority")
_TRUSTED_SITE = Path("/Library/LFL-TaskHostIssuer/runtime/site")
_ID = re.compile(r"[A-Za-z0-9_-]{8,64}\Z")
_VERBS = {
    "project": {"read", "write", "create", "rename", "delete", "build", "git_commit"},
    "app": {"observe", "edit"},
    "service": {"status", "restart"},
}
_GIT_ANCHOR = "/usr/local/lfl-git-2.98/bin/git"


def _git_bin() -> str:
    """root-owned git 2.98 anchor（macOS）优先；无 anchor（如 Linux CI）回退 /usr/bin/git。"""
    p = Path(_GIT_ANCHOR)
    try:
        st = p.stat()
    except OSError:
        return "/usr/bin/git"
    if p.is_file() and st.st_uid == 0 and (st.st_mode & 0o022) == 0:
        return _GIT_ANCHOR
    return "/usr/bin/git"


class IssuerHoldError(RuntimeError):
    pass


def require(condition: bool, code: str) -> None:
    if not condition:
        raise IssuerHoldError(code)


def _trusted_root_ancestor(path: Path, info: os.stat_result) -> bool:
    """Allow only macOS's privileged root:admin /Library group-write exception."""
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o002:
        return False
    if not info.st_mode & 0o020:
        return True
    # macOS admin (GID 80) is an OS-privileged group. Never extend this
    # exception to the dedicated TaskHostIssuer tree or to Linux.
    return (
        sys.platform == "darwin"
        and path == Path("/Library")
        and info.st_gid == 80
        and stat.S_IMODE(info.st_mode) == 0o775
    )


def canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _utc(value: object) -> datetime:
    if not isinstance(value, str):
        raise IssuerHoldError("approval_time_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise IssuerHoldError("approval_time_invalid") from exc
    require(parsed.tzinfo is not None and parsed.utcoffset() is not None, "approval_time_invalid")
    return parsed.astimezone(UTC)


def _validate_approval(approval: dict[str, Any], now: datetime) -> None:
    required = {
        "schema",
        "approval_id",
        "approved_at",
        "approved_by",
        "purpose",
        "goal_id",
        "task_id",
        "owner_session_id",
        "agent_id",
        "lane_id",
        "revision",
        "authority_epoch",
        "ttl_seconds",
        "parent_lease_id",
        "resources",
    }
    require(
        set(approval) == required and approval.get("schema") == "lfl.task-approval/v1",
        "approval_schema_invalid",
    )
    require(
        isinstance(approval["approval_id"], str) and bool(_ID.fullmatch(approval["approval_id"])),
        "approval_id_invalid",
    )
    for name in (
        "approved_by",
        "purpose",
        "goal_id",
        "task_id",
        "owner_session_id",
        "agent_id",
        "lane_id",
    ):
        require(
            isinstance(approval[name], str) and 0 < len(approval[name]) <= 256,
            "approval_identity_invalid",
        )
    for name in ("revision", "authority_epoch"):
        require(type(approval[name]) is int and approval[name] > 0, "approval_revision_invalid")
    ttl = approval["ttl_seconds"]
    require(type(ttl) is int and 1 <= ttl <= 86400, "approval_ttl_invalid")
    age = now - _utc(approval["approved_at"])
    require(timedelta(seconds=-60) <= age <= timedelta(minutes=10), "approval_stale")
    parent = approval["parent_lease_id"]
    require(
        parent is None or (isinstance(parent, str) and bool(_ID.fullmatch(parent))),
        "approval_parent_invalid",
    )
    require(parent is None, "approval_parent_chain_not_yet_supported")
    resources = approval["resources"]
    require(isinstance(resources, list) and 1 <= len(resources) <= 8, "approval_resources_invalid")
    for resource in resources:
        require(
            isinstance(resource, dict) and set(resource) == {"kind", "identity", "verbs"},
            "approval_resource_schema_invalid",
        )
        kind, identity, verbs = (resource["kind"], resource["identity"], resource["verbs"])
        require(isinstance(kind, str) and kind in _VERBS, "approval_resource_kind_invalid")
        require(
            isinstance(verbs, list)
            and bool(verbs)
            and all(isinstance(v, str) for v in verbs)
            and set(verbs).issubset(_VERBS[kind]),
            "approval_resource_verbs_invalid",
        )
        require(isinstance(identity, str) and bool(identity), "approval_resource_identity_invalid")
        if kind == "project":
            require(
                os.path.isabs(identity)
                and os.path.realpath(identity) == identity
                and os.path.isdir(identity)
                and not os.path.islink(identity)
                and identity not in ("/", "/tmp", "/private/tmp", "/Users", "/home")
                and Path(identity).parent != Path("/Users")
                and Path(identity).parent != Path("/home")
                and os.path.commonpath((identity, str(_BASE))) != identity,
                "approval_project_root_unsafe",
            )
        else:
            require(
                "/" not in identity and "\\" not in identity and "*" not in identity,
                "approval_resource_identity_invalid",
            )


# Ordinary development entry: no new key, authority store or signing schema.
_LANE_REQUEST_SCHEMA = "lfl.lane-task-lease-request/v1"
_LANE_VERBS = ["read", "write", "create", "rename", "build", "git_commit"]
_LANE_DEFAULT_TTL = 4 * 3600
_LANE_MAX_TTL = 8 * 3600
_LANE_MAX_LEDGER = 16 * 1024 * 1024

# --- Root authorization cap (Owner-approved long-term grant) -----------------
#
# Relation to the Host legacy windows, stated once: ONE lease still carries the
# unchanged legacy TTL (_LANE_DEFAULT_TTL = 4h default, _LANE_MAX_TTL = 8h
# maximum; the legacy `issue` approval keeps its own 86400s ceiling). The root
# authorization is a SEPARATE long-term grant that bounds the whole lease chain
# of ONE identity (goal/task/lane/owner): no lease issued or renewed under it
# may expire after the root window, and once that window is over issuance and
# renewal stop. An identity with no root record keeps exactly today's Host
# behaviour (no silent change); the cap takes effect the moment the Host records
# a root for that identity. Root terms are hard-capped — 7 days by default, 30
# days only for an explicitly marked large task — and a longer root is
# REJECTED, never clamped.
_ROOT_REQUEST_SCHEMA = "lfl.task-root-authorization-request/v1"
_ROOT_SCHEMA = "lfl.task-root-authorization/v1"
_ROOT_DOMAIN = b"lfl.task-root.v1"
_ROOT_DEFAULT_TERM = 7 * 24 * 3600
_ROOT_MAX_TERM = 30 * 24 * 3600
_ROOT_MAX_FILES = 256
_ROOT_MAX_LEASES = 1024


def _lane_rows(path: Path, owner: int) -> list[dict[str, Any]]:
    """Bounded, read-only snapshot of existing ledger; never import repo code as Host."""
    require(path.resolve(strict=True) == path, "lane_request_ledger_path_untrusted")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        before = os.fstat(fd)
        require(
            stat.S_ISREG(before.st_mode) and before.st_uid == owner
            and before.st_mode & 0o022 == 0 and 0 < before.st_size <= _LANE_MAX_LEDGER,
            "lane_request_ledger_untrusted",
        )
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(_LANE_MAX_LEDGER + 1)
        after = os.fstat(fd)
        require(
            len(raw) == before.st_size == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns,
            "lane_request_ledger_changed",
        )
    finally:
        os.close(fd)
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    require(all(isinstance(row, dict) for row in rows), "lane_request_ledger_invalid")
    return rows


def _lane_git(worktree: Path, *args: str) -> str:
    """Fixed read-only Git queries; no hooks, user argv or inherited Git config.

    ``safe.directory`` is honored only from protected config sources (system
    or global files); command-line ``-c`` and environment variables are not
    reliable across git versions (>= 2.35.2 ignores them entirely), so the
    only effective source here is ``GIT_CONFIG_SYSTEM``
    pointing at the root-owned issuer allowlist file maintained at issue
    time. When that file is missing or its ownership/mode is not root-only
    readable, we point git at ``/dev/null`` instead: fail-closed HOLD, never
    a silently widened trust boundary.
    """
    allowlist = _BASE / "gitconfig-safe-directories"
    try:
        st = allowlist.stat()
        trusted = (allowlist.is_file() and st.st_uid == _ISSUER_UID
                   and (st.st_mode & 0o022) == 0)
    except OSError:
        trusted = False
    result = subprocess.run(
        [_git_bin(), "-c", "core.hooksPath=/dev/null", "-c",
         "core.fsmonitor=false", "-C", str(worktree), *args],
        env={"PATH": "/usr/bin:/bin", "HOME": "/var/empty", "LC_ALL": "C",
             "GIT_CONFIG_SYSTEM": str(allowlist) if trusted else "/dev/null",
             "GIT_CONFIG_GLOBAL": "/dev/null",
             "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1"},
        capture_output=True, text=True, timeout=5, check=False,
    )
    require(
        result.returncode == 0,
        "lane_request_git_unavailable: " + result.stderr[:200],
    )
    return result.stdout.strip()


def _ensure_lane_gitconfig(worktree: Path) -> None:
    """Issuer-side maintenance of the safe.directory allowlist file.

    Trust anchoring for ``worktree`` is the Owner's live TTY confirmation of
    the lane-request payload (the issuance trust anchor), reinforced here by
    machine validation: the directory must exist, must not be root-owned
    (root-owned directory would let a future repo swap launder trust), and
    must not be world-writable. The path is additionally scrubbed for
    config-syntax metacharacters (including gitconfig wildcard characters)
    before it may enter the protected file consumed by unprivileged git.
    Appends one ``safe.directory = <worktree>`` entry (deduplicated) and
    enforces issuer-owned 0644 on the allowlist file.
    """
    try:
        st = worktree.stat()
        require(
            worktree.is_dir() and st.st_uid != 0 and (st.st_mode & 0o002) == 0,
            "lane_request_worktree_untrusted",
        )
    except OSError as exc:
        raise SystemExit("lane_request_worktree_untrusted") from exc
    scrubbed = str(worktree)
    require(
        scrubbed == scrubbed.strip()
        and all(
            c.isprintable() and c not in "\"';#*?[]" for c in scrubbed
        ),
        "lane_request_worktree_untrusted",
    )
    allowlist = _BASE / "gitconfig-safe-directories"
    entry = f"\tdirectory = {scrubbed}\n"
    try:
        existing = allowlist.read_text(encoding="utf-8") if allowlist.is_file() else ""
    except OSError:
        existing = ""
    if entry not in existing.splitlines(keepends=True):
        allowlist.parent.mkdir(parents=True, exist_ok=True)
        with allowlist.open("a", encoding="utf-8") as stream:
            stream.write(f"[safe]\n{entry}")
    # Keep the file issuer-owned 0644: the downstream _lane_git trust check
    # requires exactly issuer ownership (matching the UID462 issuer), so no
    # chown-to-root happens here. A failed chmod leaves the file untrusted —
    # the next _lane_git read fails closed to /dev/null.
    with contextlib.suppress(OSError):
        allowlist.chmod(0o644)


def _remove_lane_gitconfig_entry(worktree: Path) -> None:
    """Roll back a freshly added allowlist entry when issuance fails or the
    Owner declines; keeps the file format intact and re-asserts issuer-owned
    0644. Best-effort: a missing file or IO error leaves the state as-is (the
    next issuance deduplicates)."""
    allowlist = _BASE / "gitconfig-safe-directories"
    entry = f"\tdirectory = {worktree}\n"
    try:
        if not allowlist.is_file():
            return
        lines = allowlist.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if line != entry]
        if len(kept) != len(lines):
            allowlist.write_text("".join(kept), encoding="utf-8")
        allowlist.chmod(0o644)
    except OSError:
        pass


def _lane_snapshot(
    repo: str, workspace: str, lane_id: str, task_id: str, session_id: str,
) -> dict[str, Any]:
    """Inspect one ordinary owned linked worktree and active Goal/Task/Lane."""
    require(
        all(isinstance(v, str) and bool(_ID.fullmatch(v))
            for v in (lane_id, task_id, session_id)),
        "lane_request_identity_invalid",
    )
    require(
        all(isinstance(v, str) and os.path.isabs(v) and os.path.realpath(v) == v
            and not any(ord(c) < 32 for c in v) for v in (repo, workspace)),
        "lane_request_workspace_invalid",
    )
    root, worktree = Path(repo), Path(workspace)
    require(
        worktree.parent == root / ".worktrees" and worktree.is_dir()
        and (root / ".git").is_dir() and not (root / ".git").is_symlink()
        and (worktree / ".git").is_file() and not (worktree / ".git").is_symlink(),
        "lane_request_not_linked_worktree",
    )
    owner = root.stat().st_uid
    require(owner != 0 and worktree.stat().st_uid == owner,
            "lane_request_workspace_owner_mismatch")
    audit = root / "data" / "audit"
    lanes = _lane_rows(audit / "lanes.jsonl", owner)
    matches = [row for row in lanes if row.get("lane_id") == lane_id]
    require(len(matches) == 1, "lane_request_lane_not_unique")
    lane = matches[0]
    goal_id = lane.get("goal_id")
    require(
        lane.get("status") == "active" and lane.get("owner_session_id") == session_id
        and lane.get("worktree") == workspace
        and isinstance(goal_id, str) and bool(_ID.fullmatch(goal_id))
        and type(lane.get("version")) is int and lane["version"] > 0,
        "lane_request_lane_mismatch",
    )
    goals = [row for row in _lane_rows(audit / "goals.jsonl", owner)
             if row.get("id") == goal_id]
    require(
        len(goals) == 1 and goals[0].get("status") == "active"
        and goals[0].get("session_id") == session_id,
        "lane_request_goal_mismatch",
    )
    tasks = [row for row in _lane_rows(audit / "tasks" / f"{goal_id}.jsonl", owner)
             if row.get("task_id") == task_id]
    require(
        bool(tasks) and tasks[-1].get("goal_id") == goal_id
        and tasks[-1].get("status") == "in_progress",
        "lane_request_task_inactive",
    )
    branch, head, paths = lane.get("branch"), lane.get("head_sha"), lane.get("paths")
    require(
        isinstance(branch, str) and branch.startswith(("fix/", "feat/"))
        and isinstance(head, str) and bool(re.fullmatch(r"[0-9a-f]{40}", head))
        and isinstance(paths, list) and 0 < len(paths) <= 256
        and all(isinstance(path, str) and 0 < len(path) <= 512
                and not Path(path).is_absolute() and path != "."
                and not {"..", ".git"}.intersection(Path(path).parts)
                and not any(ord(c) < 32 for c in path) for path in paths),
        "lane_request_scope_invalid",
    )
    workspace_real = os.path.realpath(workspace)
    root_real = os.path.realpath(str(root))
    for other in lanes:
        if other is lane or other.get("status") not in ("open", "active", "verifying", "merging"):
            continue
        other_raw = other.get("worktree")
        if not isinstance(other_raw, str) or not other_raw:
            continue
        other_root = os.path.realpath(
            other_raw if os.path.isabs(other_raw) else os.path.join(root_real, other_raw)
        )
        require(
            os.path.commonpath((workspace_real, other_root)) not in
            (workspace_real, other_root),
            "lane_request_other_lane_overlap",
        )
    common = _lane_git(worktree, "rev-parse", "--git-common-dir")
    common = os.path.realpath(os.path.join(workspace, common))
    gitdir = Path(_lane_git(worktree, "rev-parse", "--absolute-git-dir"))
    require(
        _lane_git(worktree, "rev-parse", "--show-toplevel") == workspace
        and common == str(root / ".git")
        and gitdir.parent == root / ".git" / "worktrees"
        and gitdir.resolve(strict=True) == gitdir
        and (gitdir / "index").is_file() and not (gitdir / "index").is_symlink()
        and _lane_git(worktree, "symbolic-ref", "HEAD") == f"refs/heads/{branch}"
        and _lane_git(worktree, "rev-parse", "--verify", "HEAD") == head,
        "lane_request_git_identity_or_cas_conflict",
    )
    return {"goal_id": goal_id, "lane_version": lane["version"], "branch": branch,
            "head_sha": head, "paths": sorted(paths)}


def lane_request(
    *, repo: str, workspace: str, lane_id: str, task_id: str, session_id: str,
    ttl_seconds: int = _LANE_DEFAULT_TTL, now: datetime | None = None,
) -> dict[str, Any]:
    """Unprivileged request, NOT an approval or authority grant."""
    require(type(ttl_seconds) is int and 1 <= ttl_seconds <= _LANE_MAX_TTL,
            "lane_request_ttl_invalid")
    snapshot = _lane_snapshot(repo, workspace, lane_id, task_id, session_id)
    return {
        "schema": _LANE_REQUEST_SCHEMA, "request_id": "approval-" + secrets.token_hex(16),
        "created_at": (now or datetime.now(UTC)).isoformat(),
        "repo": repo, "workspace": workspace, "lane_id": lane_id, "task_id": task_id,
        "owner_session_id": session_id, "ttl_seconds": ttl_seconds, "snapshot": snapshot,
        "resources": [{"kind": "project", "identity": workspace, "verbs": _LANE_VERBS.copy()}],
    }


def _check_lane_request(request: dict[str, Any], now: datetime) -> None:
    require(
        set(request) == {"schema", "request_id", "created_at", "repo", "workspace",
                         "lane_id", "task_id", "owner_session_id", "ttl_seconds",
                         "snapshot", "resources"}
        and request["schema"] == _LANE_REQUEST_SCHEMA
        and isinstance(request["request_id"], str) and bool(_ID.fullmatch(request["request_id"]))
        and type(request["ttl_seconds"]) is int
        and 1 <= request["ttl_seconds"] <= _LANE_MAX_TTL,
        "lane_request_schema_invalid",
    )
    require(timedelta(seconds=-60) <= now - _utc(request["created_at"]) <= timedelta(minutes=30),
            "lane_request_stale")
    require(
        request["resources"] == [{"kind": "project", "identity": request["workspace"],
                                  "verbs": _LANE_VERBS}],
        "lane_request_resources_invalid",
    )
    snapshot = _lane_snapshot(
        request["repo"], request["workspace"], request["lane_id"], request["task_id"],
        request["owner_session_id"],
    )
    require(request["snapshot"] == snapshot, "lane_request_snapshot_changed")


def _owner_confirm(request: dict[str, Any], digest: str) -> bool:
    # stdin contains the untrusted request, not the Owner's confirmation.
    # A real local controlling terminal is required; no --yes or Web approval API.
    with open("/dev/tty", encoding="utf-8") as terminal_in, open(
        "/dev/tty", "w", encoding="utf-8"
    ) as terminal_out:
        require(terminal_in.isatty() and terminal_out.isatty(), "lane_request_owner_tty_required")
        terminal_out.write(
            "\nReview ONE bounded development lease (no push/merge/release):\n"
            + json.dumps(request, ensure_ascii=True, indent=2, sort_keys=True)
            + f"\nSHA256: {digest}\nType APPROVE {digest[:12]} to authorize: "
        )
        terminal_out.flush()
        return terminal_in.readline(128).strip() == f"APPROVE {digest[:12]}"


def _owner_lane_approval(
    raw: bytes, digest: str, confirm: Callable[[dict[str, Any], str], bool],
    *, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    require(
        0 < len(raw) <= 65536 and bool(re.fullmatch(r"[0-9a-f]{64}", digest))
        and hashlib.sha256(raw).hexdigest() == digest,
        "lane_request_digest_mismatch",
    )
    request = json.loads(raw)
    require(isinstance(request, dict) and raw == canonical(request) + b"\n",
            "lane_request_encoding_invalid")
    _check_lane_request(request, clock())
    require(confirm(request, digest), "lane_request_owner_declined")
    now = clock()
    _check_lane_request(request, now)
    approval = {
        "schema": "lfl.task-approval/v1", "approval_id": request["request_id"],
        "approved_at": now.isoformat(), "approved_by": "local-owner-tty",
        "purpose": f"bounded ordinary Lane development; request_sha256={digest}",
        "goal_id": request["snapshot"]["goal_id"], "task_id": request["task_id"],
        "owner_session_id": request["owner_session_id"], "agent_id": "lane-owner",
        "lane_id": request["lane_id"], "revision": 1, "authority_epoch": 1,
        "ttl_seconds": request["ttl_seconds"], "parent_lease_id": None,
        "resources": request["resources"],
    }
    _validate_approval(approval, now)
    return approval


def _envelope(key: Any, payload: dict[str, Any], domain: bytes, eddsa: Any) -> bytes:
    public = key.public_key()
    key_id = hashlib.sha256(public.export_key(format="raw")).hexdigest()[:16]
    signature = eddsa.new(key, "rfc8032").sign(domain + b"\x00" + canonical(payload))
    return canonical(
        {
            "key_id": key_id,
            "payload": payload,
            "signature": base64.b64encode(signature).decode("ascii"),
        }
    )


def issue_receipts(
    approval: dict[str, Any],
    key: Any,
    eddsa: Any,
    *,
    now: datetime | None = None,
    lease_id: str | None = None,
) -> tuple[bytes, bytes, str]:
    """Construct ONLY the fixed Task Lease/State schemas after Owner approval."""
    clock = now or datetime.now(UTC)
    require(clock.tzinfo is not None and clock.utcoffset() is not None, "approval_time_invalid")
    clock = clock.astimezone(UTC)
    _validate_approval(approval, clock)
    ident = lease_id or "lease-" + secrets.token_hex(16)
    require(bool(_ID.fullmatch(ident)), "lease_id_invalid")
    lease = {
        "schema": "lfl.task-capability-lease/v1",
        "lease_id": ident,
        "goal_id": approval["goal_id"],
        "task_id": approval["task_id"],
        "owner_session_id": approval["owner_session_id"],
        "agent_id": approval["agent_id"],
        "lane_id": approval["lane_id"],
        "revision": approval["revision"],
        "issued_at": clock.isoformat(),
        "expires_at": (clock + timedelta(seconds=approval["ttl_seconds"])).isoformat(),
        "authority_epoch": approval["authority_epoch"],
        "parent_lease_id": approval["parent_lease_id"],
        "resources": approval["resources"],
    }
    # Root authorization hard cap: a lease may never outlive the identity's
    # root window when one is in force (no root record keeps legacy behaviour).
    _enforce_root_window(lease, key=key, eddsa=eddsa, now=clock)
    state = {
        "schema": "lfl.task-lease-state/v1",
        "lease_id": ident,
        "lease_revision": lease["revision"],
        "lease_sha256": hashlib.sha256(canonical(lease)).hexdigest(),
        "authority_epoch": lease["authority_epoch"],
        "status": "active",
    }
    return (
        _envelope(key, lease, b"lfl.task-lease.v1", eddsa),
        _envelope(key, state, b"lfl.task-lease-state.v1", eddsa),
        ident,
    )


def revoked_state(lease_document: bytes, key: Any, eddsa: Any) -> tuple[bytes, str]:
    """Sign an irreversible revoked state for the exact existing lease."""
    try:
        lease_doc = json.loads(lease_document)
        lease = lease_doc["payload"]
    except (ValueError, KeyError, TypeError) as exc:
        raise IssuerHoldError("lease_receipt_invalid") from exc
    require(
        lease.get("schema") == "lfl.task-capability-lease/v1"
        and isinstance(lease.get("lease_id"), str)
        and bool(_ID.fullmatch(lease["lease_id"])),
        "lease_receipt_invalid",
    )
    # Do not revoke an unverified/forged lease by merely trusting its JSON.
    expected = _envelope(key, lease, b"lfl.task-lease.v1", eddsa)
    require(
        json.loads(expected)["signature"] == lease_doc.get("signature"),
        "lease_receipt_signature_invalid",
    )
    state = {
        "schema": "lfl.task-lease-state/v1",
        "lease_id": lease["lease_id"],
        "lease_revision": lease["revision"],
        "lease_sha256": hashlib.sha256(canonical(lease)).hexdigest(),
        "authority_epoch": lease["authority_epoch"],
        "status": "revoked",
    }
    return _envelope(key, state, b"lfl.task-lease-state.v1", eddsa), lease["lease_id"]


def _crypto() -> tuple[Any, Any]:
    """Only root-owned frozen runtime modules are importable in production."""
    parent = _TRUSTED_SITE
    while True:
        info = parent.lstat()
        require(
            _trusted_root_ancestor(parent, info),
            "issuer_crypto_runtime_untrusted",
        )
        if parent == parent.parent:
            break
        parent = parent.parent
    sys.path.insert(0, str(_TRUSTED_SITE))
    from Crypto.PublicKey import ECC
    from Crypto.Signature import eddsa

    trusted = _TRUSTED_SITE.resolve(strict=True)
    for module in (ECC, eddsa):
        require(
            Path(module.__file__).resolve(strict=True).is_relative_to(trusted),
            "issuer_crypto_module_untrusted",
        )
    return ECC, eddsa


def _check_installed(*, bootstrap: bool = False) -> None:
    expected_uid = 0 if bootstrap else _ISSUER_UID
    require(os.getuid() == expected_uid and os.geteuid() == expected_uid, "issuer_uid_invalid")
    require(bool(sys.flags.isolated and sys.flags.no_site), "issuer_python_not_isolated")
    installed = _BASE.parent / "bin" / "task_lease_issuer.py"
    info = installed.lstat()
    parent = installed.parent
    while True:
        st = parent.lstat()
        require(
            _trusted_root_ancestor(parent, st),
            "issuer_install_parent_untrusted",
        )
        if parent == parent.parent:
            break
        parent = parent.parent
    require(
        Path(__file__).resolve(strict=True) == installed
        and stat.S_ISREG(info.st_mode)
        and info.st_uid == 0
        and info.st_mode & 0o222 == 0,
        "issuer_install_untrusted",
    )
    for path, uid, private in (
        (_BASE, 0, False),
        (_BASE / "private", _ISSUER_UID, True),
        (_BASE / "private" / "approvals", _ISSUER_UID, True),
        (_BASE / "private" / "consumed", _ISSUER_UID, True),
        (_BASE / "leases", _ISSUER_UID, False),
        (_BASE / "states", _ISSUER_UID, False),
        (_BASE / "bindings", _ISSUER_UID, False),
    ):
        st = path.lstat()
        require(
            stat.S_ISDIR(st.st_mode)
            and st.st_uid == uid
            and st.st_mode & 0o022 == 0
            and (not private or st.st_mode & 0o077 == 0),
            "issuer_directory_untrusted",
        )


def _initialize_lane_gitconfig(directory: Path, gid: int) -> str:
    """Create only the missing issuer allowlist; never rewrite an existing file.

    Called by the installed root-only bootstrap after the trusted path checks.
    No key, approval, binding, or lease is opened by this operation.
    """
    name = "gitconfig-safe-directories"
    parent_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require(_trusted_root_ancestor(directory, os.fstat(parent_fd)),
                "issuer_directory_untrusted")
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=parent_fd)
        except FileExistsError:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=parent_fd)
            try:
                st = os.fstat(fd)
                require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1
                        and st.st_uid == _ISSUER_UID and st.st_gid == gid
                        and stat.S_IMODE(st.st_mode) == 0o644,
                        "issuer_lane_gitconfig_untrusted")
            finally:
                os.close(fd)
            return "ALREADY_INITIALIZED"
        try:
            os.fchown(fd, _ISSUER_UID, gid)
            os.fchmod(fd, 0o644)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.fsync(parent_fd)
        return "INITIALIZED"
    finally:
        os.close(parent_fd)


def _read_owned(path: Path, *, mode_private: bool) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        require(
            stat.S_ISREG(st.st_mode)
            and st.st_uid == _ISSUER_UID
            and st.st_nlink == 1
            and (st.st_mode & (0o077 if mode_private else 0o022)) == 0
            and 0 < st.st_size <= 65536,
            "issuer_file_untrusted",
        )
        raw = os.read(fd, 65537)
        require(len(raw) == st.st_size, "issuer_file_changed")
        return raw
    finally:
        os.close(fd)


def _read_root_trust(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        require(
            stat.S_ISREG(st.st_mode)
            and st.st_uid == 0
            and st.st_nlink == 1
            and st.st_mode & 0o022 == 0
            and 0 < st.st_size <= 65536,
            "issuer_root_trust_untrusted",
        )
        raw = os.read(fd, 65537)
        require(len(raw) == st.st_size, "issuer_root_trust_changed")
        return raw
    finally:
        os.close(fd)


def _verify_public_trust(key: Any, ecc_module: Any) -> None:
    trust = json.loads(_read_root_trust(_BASE / "trust.json"))
    public_pem = _read_root_trust(_BASE / "public_key.pem")
    require(
        isinstance(trust, dict)
        and set(trust) == {"schema", "issuer_uid", "public_key_sha256"}
        and trust["schema"] == "lfl.task-authority-trust/v1"
        and type(trust["issuer_uid"]) is int
        and trust["issuer_uid"] == _ISSUER_UID
        and trust["public_key_sha256"] == hashlib.sha256(public_pem).hexdigest(),
        "issuer_public_trust_mismatch",
    )
    pub = ecc_module.import_key(public_pem)
    require(
        pub.export_key(format="raw") == key.public_key().export_key(format="raw"),
        "issuer_public_key_mismatch",
    )


def _sync_parent_directory(path: Path) -> None:
    """Persist the directory entry, not just the file contents, before success."""
    fd = os.open(
        path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    )
    try:
        require(stat.S_ISDIR(os.fstat(fd).st_mode), "issuer_sync_parent_untrusted")
        os.fsync(fd)
    finally:
        os.close(fd)


def _create(path: Path, raw: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            written = stream.write(raw)
            require(written == len(raw), "issuer_write_incomplete")
            stream.flush()
            # os.open's mode is masked by the Host process umask (normally 077).
            # Public signed receipts must remain readable by the Owner process.
            os.fchmod(fd, mode)
            os.fsync(stream.fileno())
    finally:
        os.close(fd)
    _sync_parent_directory(path)


def _publish_binding_directory(directory: Path) -> None:
    """Make only an issuer-owned, non-symlink session directory readable."""
    fd = os.open(
        directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    )
    try:
        info = os.fstat(fd)
        require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == _ISSUER_UID
            and info.st_mode & 0o022 == 0,
            "issuer_binding_dir_untrusted",
        )
        os.fchmod(fd, 0o755)
        os.fsync(fd)
    finally:
        os.close(fd)
    _sync_parent_directory(directory)


def _replace_state_durable(temporary: Path, state_path: Path) -> None:
    """REVOKED must not be reported until its rename survives a crash."""
    os.replace(temporary, state_path)
    _sync_parent_directory(state_path)


def _audit(event: str, lease_id: str, approval_id: str = "") -> None:
    path = _BASE / "private" / "task-issuer-audit.jsonl"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        raw = (
            canonical(
                {
                    "ts": datetime.now(UTC).isoformat(),
                    "event": event,
                    "lease_id": lease_id,
                    "approval_id": approval_id,
                }
            )
            + b"\n"
        )
        view = memoryview(raw)
        while view:
            written = os.write(fd, view)
            require(written > 0, "issuer_audit_write_incomplete")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    _sync_parent_directory(path)


def _issue_approved(approval: dict[str, Any], key: Any, eddsa: Any) -> dict[str, Any]:
    approval_id = approval["approval_id"]
    lease_doc, state_doc, ident = issue_receipts(approval, key, eddsa)
    # A reviewed Owner approval is one-shot; O_EXCL is the CAS.
    _create(
        _BASE / "private" / "consumed" / f"{approval_id}.used",
        ident.encode("ascii"),
        0o600,
    )
    _audit("issue_intent", ident, approval_id)
    _create(_BASE / "leases" / f"{ident}.json", lease_doc, 0o644)
    _create(_BASE / "states" / f"{ident}.json", state_doc, 0o644)
    # Session selection is issuer-owned, never an LFL/model input.
    # Old bindings remain for audit; runtime ignores revoked/expired
    # leases and refuses multiple concurrently active candidates.
    session_digest = hashlib.sha256(
        approval["owner_session_id"].encode("utf-8")
    ).hexdigest()
    binding_dir = _BASE / "bindings" / session_digest
    with contextlib.suppress(FileExistsError):
        binding_dir.mkdir(mode=0o755)
    _publish_binding_directory(binding_dir)
    _create(
        binding_dir / f"{ident}.json",
        canonical(
            {
                "schema": "lfl.task-session-binding/v1",
                "owner_session_id": approval["owner_session_id"],
                "lease_id": ident,
            }
        ),
        0o644,
    )
    _audit("issue_published", ident, approval_id)
    return {"decision": "SIGNED", "lease_id": ident}


@contextlib.contextmanager
def _session_issue_lock(session_id: str):
    """Serialize existing issuer publications for one session, not task execution."""
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    path = _BASE / "private" / f"issue-{digest}.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == _ISSUER_UID
                and info.st_nlink == 1 and info.st_mode & 0o077 == 0,
                "issuer_session_lock_untrusted")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _require_no_active_binding(session_id: str, now: datetime) -> None:
    """Do not turn an existing valid authorization into ambiguous bindings."""
    directory = _BASE / "bindings" / hashlib.sha256(session_id.encode()).hexdigest()
    if not os.path.lexists(directory):
        return
    info = directory.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == _ISSUER_UID
            and info.st_mode & 0o022 == 0, "issuer_binding_dir_untrusted")
    files = list(directory.iterdir())
    require(len(files) <= 256, "issuer_bindings_unavailable")
    for path in files:
        require(path.suffix == ".json" and bool(_ID.fullmatch(path.stem)),
                "issuer_binding_invalid")
        binding = json.loads(_read_owned(path, mode_private=False))
        require(binding == {"schema": "lfl.task-session-binding/v1",
                            "owner_session_id": session_id, "lease_id": path.stem},
                "issuer_binding_invalid")
        lease = json.loads(_read_owned(_BASE / "leases" / path.name, mode_private=False))["payload"]
        state = json.loads(_read_owned(_BASE / "states" / path.name, mode_private=False))["payload"]
        require(lease["lease_id"] == state["lease_id"] == path.stem
                and lease["owner_session_id"] == session_id
                and state["lease_sha256"] == hashlib.sha256(canonical(lease)).hexdigest()
                and state["lease_revision"] == lease["revision"]
                and state["authority_epoch"] == lease["authority_epoch"]
                and state["status"] in ("active", "revoked"), "issuer_binding_invalid")
        require(state["status"] == "revoked" or _utc(lease["expires_at"]) <= now,
                "issuer_session_already_authorized")


def _issue_lane_request(raw: bytes, digest: str, key: Any, eddsa: Any) -> dict[str, Any]:
    def confirm(request: dict[str, Any], fingerprint: str) -> bool:
        _require_no_active_binding(request["owner_session_id"], datetime.now(UTC))
        return _owner_confirm(request, fingerprint)

    # The UID462 live git re-checks inside _owner_lane_approval need a
    # safe.directory allowlist entry (modern git ignores -c / env for
    # safe.directory), so allowlist maintenance must precede them. The Owner's
    # live TTY confirmation remains the trust anchor: if confirmation or any
    # later step fails, the freshly added entry is rolled back.
    approval_workspace = Path(str(json.loads(raw)["workspace"]))
    _ensure_lane_gitconfig(approval_workspace)
    try:
        approval = _owner_lane_approval(raw, digest, confirm)
    except (IssuerHoldError, SystemExit, OSError):
        _remove_lane_gitconfig_entry(approval_workspace)
        raise
    with _session_issue_lock(approval["owner_session_id"]):
        _require_no_active_binding(approval["owner_session_id"], datetime.now(UTC))
        # Stronger than the binding scan: an unbound but still valid lease of
        # this identity would otherwise become a second concurrent authority.
        if _active_lease_ids(
            approval["owner_session_id"], datetime.now(UTC), key, eddsa
        ):
            raise IssuerHoldError("issuer_identity_dual_lease")
        # Check again under the publication lock; no silent adoption of a new Lane.
        _check_lane_request(json.loads(raw), datetime.now(UTC))
        _ensure_lane_gitconfig(approval_workspace)
        _create(_BASE / "private" / "approvals" / f"{approval['approval_id']}.json",
                canonical(approval), 0o600)
        return _issue_approved(approval, key, eddsa)


def _v13_installed_lease_documents(lease_id: str) -> tuple[bytes, bytes, dict[str, Any]]:
    """Read the exact prior lease/state documents from the installed trust root."""
    require(bool(_ID.fullmatch(lease_id)), "lease_id_invalid")
    lease_doc = _read_owned(_BASE / "leases" / f"{lease_id}.json", mode_private=False)
    state_doc = _read_owned(_BASE / "states" / f"{lease_id}.json", mode_private=False)
    payload = json.loads(lease_doc)["payload"]
    require(
        isinstance(payload, dict) and payload.get("lease_id") == lease_id,
        "v13_prior_lease_invalid",
    )
    return lease_doc, state_doc, payload


def _v13_repo_audit_dir(workspace: str) -> Path:
    """Derive the repo data/audit ledger root from a real linked worktree."""
    require(bool(workspace), "v13_workspace_required")
    common = Path(
        _lane_git(Path(workspace), "rev-parse", "--path-format=absolute", "--git-common-dir")
    )
    require(common.name == ".git" and common.is_dir(), "v13_repo_root_untrusted")
    audit = common.parent / "data" / "audit"
    require(audit.is_dir(), "v13_audit_dir_unavailable")
    return audit


def _v13_ledger_rows(path: Path) -> list[dict[str, Any]]:
    require(path.is_file(), "v13_ledger_missing")
    return _lane_rows(path, path.stat().st_uid)


def _v13_lane_row(audit: Path, lane_id: str) -> dict[str, Any]:
    require(bool(_ID.fullmatch(lane_id or "")), "v13_request_invalid")
    rows = [
        row for row in _v13_ledger_rows(audit / "lanes.jsonl")
        if row.get("lane_id") == lane_id
    ]
    require(bool(rows), "v13_lane_row_missing")
    return rows[-1]


def _v13_task_row(audit: Path, goal_id: str, task_id: str) -> dict[str, Any]:
    require(
        bool(_ID.fullmatch(goal_id or "")) and bool(_ID.fullmatch(task_id or "")),
        "v13_request_invalid",
    )
    rows = [
        row for row in _v13_ledger_rows(audit / "tasks" / f"{goal_id}.jsonl")
        if row.get("task_id") == task_id
    ]
    require(bool(rows), "v13_task_row_missing")
    return rows[-1]


def _v13_latest_revise_digest(audit: Path, lane_id: str) -> str:
    """Host-collected REVISE evidence digest from the review obligation ledger.

    Returns "" when the ledger carries no revise_or_fail record for the
    lane; the recovery plan then holds with ``recovery_evidence_missing``
    (fail closed) instead of trusting a caller-supplied digest.
    """
    path = audit / "review_obligations.jsonl"
    if not path.is_file():
        return ""
    digest = ""
    recorded = ""
    for row in _v13_ledger_rows(path):
        if row.get("lane_id") != lane_id or row.get("state") != "revise_or_fail":
            continue
        value = row.get("batch_diff_sha256")
        stamp = str(row.get("recorded_at") or "")
        if isinstance(value, str) and _HEX64.fullmatch(value) and stamp >= recorded:
            digest, recorded = value, stamp
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("keygen", "issue", "revoke", "lane-request", "issue-lane", "init-lane-gitconfig", "renew-v13", "recovery-v13", "root-authorize"), required=True)
    parser.add_argument("--approval-id", default="")
    parser.add_argument("--lease-id", default="")
    parser.add_argument("--repo", default="")
    parser.add_argument("--workspace", default="")
    parser.add_argument("--lane-id", default="")
    parser.add_argument("--task-id", default="")
    parser.add_argument("--session-id", default="")
    parser.add_argument("--ttl-seconds", type=int, default=_LANE_DEFAULT_TTL)
    parser.add_argument("--request-sha256", default="")
    args = parser.parse_args(argv)
    try:
        if args.mode == "lane-request":
            require(os.getuid() == os.geteuid() and os.getuid() not in (0, _ISSUER_UID),
                    "lane_request_requires_unprivileged_owner")
            request = lane_request(
                repo=args.repo, workspace=args.workspace, lane_id=args.lane_id,
                task_id=args.task_id, session_id=args.session_id, ttl_seconds=args.ttl_seconds,
            )
            print(canonical(request).decode("utf-8"))
            return 0
        if args.mode == "init-lane-gitconfig":
            require(not args.approval_id and not args.lease_id and not args.repo
                    and not args.workspace and not args.lane_id and not args.task_id
                    and not args.session_id and not args.request_sha256
                    and args.ttl_seconds == _LANE_DEFAULT_TTL,
                    "issuer_bootstrap_arguments_invalid")
            _check_installed(bootstrap=True)
            import pwd

            account = pwd.getpwuid(_ISSUER_UID)
            require(account.pw_name == "_lfl_dual_witness", "issuer_uid_invalid")
            result = {"decision": _initialize_lane_gitconfig(_BASE, account.pw_gid)}
            print(json.dumps(result, sort_keys=True))
            return 0
        if args.mode in ("renew-v13", "recovery-v13"):
            # V13 candidate CLI entries: explicit opt-in, installed trust
            # root only, zero change to the six legacy modes. The issuing
            # logic lives in renew_lease_v13_candidate / issue_v13_recovery;
            # this layer only loads the trusted key, reads the real prior
            # documents and assembles Host-collected facts from the
            # protected ledgers. It never widens scope or self-approves.
            require(bool(_ID.fullmatch(args.lease_id)), "lease_id_invalid")
            require(
                not args.approval_id and not args.repo and not args.task_id
                and not args.session_id and not args.lane_id,
                "v13_arguments_invalid",
            )
            if args.mode == "renew-v13":
                require(
                    not args.workspace and not args.request_sha256,
                    "v13_arguments_invalid",
                )
            else:
                require(
                    bool(args.workspace) and bool(args.request_sha256)
                    and args.ttl_seconds == _LANE_DEFAULT_TTL,
                    "v13_arguments_invalid",
                )
            _check_installed()
            # P1-4 trust boundary: real V13 issuance (renew/recovery with the
            # installed root key) is OFF by default and can only be enabled
            # by the trusted Host installation — an issuer-uid-owned, strict
            # regular marker file. This gate is independent from the runtime
            # shadow-probe observation marker, which never grants signing.
            require(_v13_real_issuance_enabled(), "v13_real_issuance_not_enabled")
            ecc_module, eddsa = _crypto()
            key_path = _BASE / "private" / "task-ed25519.pem"
            key = ecc_module.import_key(_read_owned(key_path, mode_private=True))
            _verify_public_trust(key, ecc_module)
            lease_doc, state_doc, prior = _v13_installed_lease_documents(args.lease_id)
            if args.mode == "renew-v13":
                result = renew_lease_v13_candidate(
                    lease_doc, state_doc, key, eddsa,
                    now=datetime.now(UTC), ttl_seconds=args.ttl_seconds,
                )
            else:
                raw = sys.stdin.buffer.read(65537)
                require(
                    hashlib.sha256(raw).hexdigest() == args.request_sha256,
                    "v13_request_digest_mismatch",
                )
                request_payload = json.loads(raw)
                require(
                    isinstance(request_payload, dict)
                    and request_payload.get("schema") == _RECOVERY_SCHEMA,
                    "v13_request_invalid",
                )
                require(
                    request_payload.get("goal_id") == prior.get("goal_id"),
                    "v13_prior_goal_mismatch",
                )
                audit = _v13_repo_audit_dir(args.workspace)
                request_lane_id = str(request_payload.get("lane_id") or "")
                facts: dict[str, Any] = {
                    "prior_lease_document": lease_doc,
                    "prior_state_document": state_doc,
                    "prior_lease_state": (
                        "revoked"
                        if json.loads(state_doc)["payload"].get("status") == "revoked"
                        else "expired"
                    ),
                    "lane": _v13_lane_row(audit, request_lane_id),
                    "task": _v13_task_row(
                        audit,
                        str(request_payload.get("goal_id") or ""),
                        str(request_payload.get("task_id") or ""),
                    ),
                    "revise_evidence_digest": _v13_latest_revise_digest(
                        audit, request_lane_id
                    ),
                }
                successor_id = str(request_payload.get("successor_task_id") or "")
                if request_payload.get("recovery_kind") == "RESUME_AFTER_TASK_DONE":
                    require(bool(_ID.fullmatch(successor_id)), "v13_request_invalid")
                    facts["successor_task"] = _v13_task_row(
                        audit,
                        str(request_payload.get("goal_id") or ""),
                        successor_id,
                    )
                result = issue_v13_recovery(
                    facts, request_payload, key, eddsa, now=datetime.now(UTC),
                )
            print(json.dumps(result, sort_keys=True))
            # A HOLD verdict is a refusal: report it and exit non-zero.
            return 0 if result.get("decision") == "SIGNED" else 1
        _check_installed()
        ecc_module, eddsa = _crypto()
        key_path = _BASE / "private" / "task-ed25519.pem"
        if args.mode == "keygen":
            require(not key_path.exists(), "issuer_key_already_exists")
            key = ecc_module.generate(curve="Ed25519")
            _create(key_path, key.export_key(format="PEM").encode(), 0o600)
            _create(
                _BASE / "private" / "task-public.pending.pem",
                key.public_key().export_key(format="PEM").encode(),
                0o600,
            )
            result = {"decision": "KEY_CREATED", "public_pending": True}
        else:
            key = ecc_module.import_key(_read_owned(key_path, mode_private=True))
            _verify_public_trust(key, ecc_module)
            if args.mode == "issue":
                require(bool(_ID.fullmatch(args.approval_id)), "approval_id_invalid")
                approval_raw = _read_owned(
                    _BASE / "private" / "approvals" / f"{args.approval_id}.json",
                    mode_private=True,
                )
                approval = json.loads(approval_raw)
                require(
                    isinstance(approval, dict) and approval.get("approval_id") == args.approval_id,
                    "approval_id_mismatch",
                )
                _validate_approval(approval, datetime.now(UTC))
                with _session_issue_lock(approval["owner_session_id"]):
                    result = _issue_approved(approval, key, eddsa)
            elif args.mode == "issue-lane":
                require(not args.approval_id and not args.lease_id and not args.repo
                        and not args.workspace and not args.lane_id and not args.task_id
                        and not args.session_id and args.ttl_seconds == _LANE_DEFAULT_TTL,
                        "lane_request_arguments_invalid")
                result = _issue_lane_request(sys.stdin.buffer.read(65537),
                                             args.request_sha256, key, eddsa)
            elif args.mode == "root-authorize":
                require(not args.approval_id and not args.lease_id and not args.repo
                        and not args.workspace and not args.lane_id and not args.task_id
                        and not args.session_id
                        and args.ttl_seconds == _LANE_DEFAULT_TTL
                        and bool(re.fullmatch(r"[0-9a-f]{64}", args.request_sha256)),
                        "root_request_arguments_invalid")
                result = _issue_root_request(sys.stdin.buffer.read(65537),
                                             args.request_sha256, key, eddsa)
            else:
                require(bool(_ID.fullmatch(args.lease_id)), "lease_id_invalid")
                lease_doc = _read_owned(
                    _BASE / "leases" / f"{args.lease_id}.json", mode_private=False
                )
                state_doc, ident = revoked_state(lease_doc, key, eddsa)
                state_path = _BASE / "states" / f"{ident}.json"
                existing = _read_owned(state_path, mode_private=False)
                require(
                    json.loads(existing)["payload"].get("status") == "active",
                    "issuer_lease_not_active",
                )
                _audit("revoke_intent", ident)
                temporary = _BASE / "states" / (f".{ident}.{secrets.token_hex(8)}.tmp")
                _create(temporary, state_doc, 0o644)
                _replace_state_durable(temporary, state_path)
                _audit("revoke_published", ident)
                result = {"decision": "REVOKED", "lease_id": ident}
        print(json.dumps(result, sort_keys=True))
        return 0
    except (IssuerHoldError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        code = str(exc) if isinstance(exc, IssuerHoldError) else type(exc).__name__
        print(json.dumps({"decision": "HOLD", "reason": code}, sort_keys=True))
        return 1


# NOTE(P1-1 real CLI entry): the ``__main__`` block used to sit here, in the
# MIDDLE of the file, above the V13 candidate definitions. A real process run
# (``python -I -S scripts/host_task_lease_issuer.py renew-v13|recovery-v13``)
# executes module top-level statements in order: ``main()`` was invoked before
# ``renew_lease_v13_candidate``/``issue_v13_recovery`` were defined, so every
# real CLI recovery/renew invocation died with NameError. The block now lives
# at the very end of the file, after ALL definitions.


# --- V13 candidate (P0-1/2): shadow recovery plan (pure; unused by main) ------
#
# Unified deadlock recovery drafts (Owner-directed 2026-12-06):
#
# Case-D1 RESUME_AFTER_TASK_DONE: the task reached "done" while its Host
# lease is still binding, so the ordinary lane_request snapshot gate
# (task must be in_progress) plus _require_no_active_binding deadlock the
# original owner. The plan requires the prior lease to be already expired
# or revoked (an ACTIVE prior lease must first go through the real
# revoked_state path) and a real in_progress successor task on the same
# goal; the done task is never revived.
#
# Case-D2 REWORK_FROM_VERIFYING: the lane is parked in "verifying"
# (independent review returned REVISE) while the lease already expired;
# _lane_snapshot only accepts "active", so no rework lease can be
# requested either. The plan binds the Host-collected REVISE evidence
# digest and stays strictly inside the lane's registered paths.
#
# This function is a pure specification with executable counterexamples:
# facts must come from a trusted Host reading the protected ledgers; it
# never reads, signs, mutates or widens anything, and the ordinary
# issuance path (main) never calls it until the V13 candidate is
# formally installed and enabled by the trusted Host.

_RECOVERY_SCHEMA = "lfl.lease-recovery-request/v1"
_RECOVERY_KINDS = ("REWORK_FROM_VERIFYING", "RESUME_AFTER_TASK_DONE")
_HEX64 = re.compile(r"[0-9a-f]{64}")


def _recovery_hold(reason_code):
    return {"decision": "HOLD", "reason_code": reason_code, "plan": None}


def _v13_valid_request_paths(paths: object) -> TypeGuard[list[str]]:
    return (
        isinstance(paths, list)
        and bool(paths)
        and all(
            isinstance(p, str)
            and 0 < len(p) <= 512
            and not Path(p).is_absolute()
            and p != "."
            and not {"..", ".git"}.intersection(Path(p).parts)
            and not any(ord(c) < 32 for c in p)
            for p in paths
        )
    )


def v13_shadow_recovery_plan(facts, request, *, now):
    """Validate one lfl.lease-recovery-request/v1 draft against
    Host-collected facts and return the plan the issuer WOULD follow.

    Returns {"decision": "PLAN_OK"|"HOLD", "reason_code": ..., "plan"}.
    Fail-closed: any malformed field, identity mismatch, scope expansion,
    still-active prior lease or missing evidence holds with a stable
    reason code. Pure: no ledger access, no signing, no mutation.
    """
    del now  # facts are Host-collected snapshots; the plan itself is not time-gated
    if not isinstance(facts, dict) or not isinstance(request, dict):
        return _recovery_hold("recovery_request_invalid")
    if (
        request.get("schema") != _RECOVERY_SCHEMA
        or request.get("recovery_kind") not in _RECOVERY_KINDS
    ):
        return _recovery_hold("recovery_request_invalid")
    kind = request["recovery_kind"]
    for field in ("lane_id", "goal_id", "task_id", "owner_session_id"):
        value = request.get(field)
        if not isinstance(value, str) or not _ID.fullmatch(value):
            return _recovery_hold("recovery_request_invalid")
    ttl = request.get("ttl_seconds")
    if not isinstance(ttl, int) or isinstance(ttl, bool) or not 1 <= ttl <= _LANE_MAX_TTL:
        return _recovery_hold("recovery_ttl_invalid")
    paths = request.get("requested_paths")
    if not _v13_valid_request_paths(paths):
        return _recovery_hold("recovery_scope_invalid")

    lane = facts.get("lane") or {}
    task = facts.get("task") or {}
    lane_paths = lane.get("paths")
    if not isinstance(lane_paths, list) or not lane.get("lane_id"):
        return _recovery_hold("recovery_lane_state_invalid")
    if any(p not in lane_paths for p in paths):
        return _recovery_hold("recovery_scope_expansion_denied")
    if (
        lane.get("lane_id") != request["lane_id"]
        or lane.get("goal_id") != request["goal_id"]
        or lane.get("owner_session_id") != request["owner_session_id"]
        or task.get("task_id") != request["task_id"]
        or task.get("goal_id") != request["goal_id"]
    ):
        return _recovery_hold("recovery_identity_mismatch")
    if task.get("status") not in ("in_progress", "done"):
        return _recovery_hold("recovery_task_inactive")

    if kind == "REWORK_FROM_VERIFYING":
        if lane.get("status") != "verifying":
            return _recovery_hold("recovery_lane_state_invalid")
        if task.get("status") != "in_progress":
            return _recovery_hold("recovery_task_inactive")
        host_digest = facts.get("revise_evidence_digest")
        if not isinstance(host_digest, str) or not _HEX64.fullmatch(host_digest):
            return _recovery_hold("recovery_evidence_missing")
        if request.get("evidence_digest") != host_digest:
            return _recovery_hold("recovery_evidence_mismatch")
        bound_task = request["task_id"]
    else:  # RESUME_AFTER_TASK_DONE
        if lane.get("status") != "active":
            return _recovery_hold("recovery_lane_state_invalid")
        if task.get("status") != "done":
            return _recovery_hold("recovery_task_inactive")
        successor = facts.get("successor_task") or {}
        if (
            not successor.get("task_id")
            or successor.get("task_id") == request["task_id"]
            or successor.get("goal_id") != request["goal_id"]
            or successor.get("status") != "in_progress"
        ):
            return _recovery_hold("recovery_successor_task_missing")
        bound_task = successor["task_id"]

    prior = facts.get("prior_lease_state")
    if prior == "active":
        # an unexpired binding must first be revoked through the real
        # revoked_state path; never silently rebind over a live lease
        return _recovery_hold("recovery_prior_lease_still_active")
    if prior not in ("expired", "revoked"):
        return _recovery_hold("recovery_prior_lease_state_unknown")

    return {
        "decision": "PLAN_OK",
        "reason_code": "recovery_plan_validated",
        "plan": {
            "recovery_kind": kind,
            "lane_id": request["lane_id"],
            "goal_id": request["goal_id"],
            "task_id": bound_task,
            "scope": sorted(paths),
            "ttl_seconds": ttl,
            "lane_version": lane.get("version"),
            "next_step": (
                "host_lane_request"
                if kind == "REWORK_FROM_VERIFYING"
                else "host_lane_request_after_successor_binding"
            ),
        },
    }


# ---------------------------------------------------------------------------
# V13 candidate real issuance: renewal and recovery (REWORK/RESUME).
#
# Function-level API only. The installed production CLI (main) never routes
# here: enabling these paths is a trusted-Host installation decision
# (DESIGN-20261206-LFL-V13 §13.1). Signing keys are injected parameters —
# a production caller passes the root-owned issuer key, tests pass ephemeral
# keys — so this file alone never mints a production credential.
#
# Scope is always inherited verbatim from a cryptographically verified prior
# lease: goal, task identity comes from the validated plan, session/agent/
# lane/resources/authority-epoch are pinned, revision advances, and the
# parent chain stays None because the runtime refuses unverified chains.
#
# Crash-safety ordering (every intermediate state is fail-closed):
#   renewal: verify prior → persist successor (not yet discoverable) →
#     revoke the prior state durably → publish the successor binding. A
#     crash before the last step leaves either the still-prior lease or
#     zero discoverable authority; a re-run converges idempotently via the
#     deterministic successor id. Double authority is unreachable.
#   recovery: pure plan gate → verify prior documents → pin scope →
#     persist successor → publish binding. No live prior lease can be
#     shadowed: the plan holds on prior == "active" and the fresh state is
#     re-checked under the publication lock.
# ---------------------------------------------------------------------------


def _v13_sign_lease_pair(lease: dict[str, Any], key: Any, eddsa: Any) -> tuple[bytes, bytes, str]:
    """Sign one lease payload into the fixed lease/state document pair."""
    require(bool(_ID.fullmatch(lease.get("lease_id") or "")), "lease_id_invalid")
    state = {
        "schema": "lfl.task-lease-state/v1",
        "lease_id": lease["lease_id"],
        "lease_revision": lease["revision"],
        "lease_sha256": hashlib.sha256(canonical(lease)).hexdigest(),
        "authority_epoch": lease["authority_epoch"],
        "status": "active",
    }
    return (
        _envelope(key, lease, b"lfl.task-lease.v1", eddsa),
        _envelope(key, state, b"lfl.task-lease-state.v1", eddsa),
        lease["lease_id"],
    )


def _v13_verify_lease_document(document: bytes | str, key: Any, eddsa: Any) -> dict[str, Any]:
    """Parse and cryptographically verify one lease envelope against key."""
    try:
        doc = json.loads(document)
        payload = doc["payload"]
    except (ValueError, KeyError, TypeError) as exc:
        raise IssuerHoldError("v13_lease_document_invalid") from exc
    require(
        isinstance(payload, dict)
        and payload.get("schema") == "lfl.task-capability-lease/v1"
        and isinstance(payload.get("lease_id"), str)
        and bool(_ID.fullmatch(payload["lease_id"])),
        "v13_lease_document_invalid",
    )
    expected = json.loads(_envelope(key, payload, b"lfl.task-lease.v1", eddsa))
    require(expected["signature"] == doc.get("signature"), "v13_lease_signature_invalid")
    return payload


def _v13_verify_state_document(document: bytes | str, key: Any, eddsa: Any) -> dict[str, Any]:
    """Parse and cryptographically verify one lease-state envelope."""
    try:
        doc = json.loads(document)
        payload = doc["payload"]
    except (ValueError, KeyError, TypeError) as exc:
        raise IssuerHoldError("v13_state_document_invalid") from exc
    require(
        isinstance(payload, dict)
        and payload.get("schema") == "lfl.task-lease-state/v1"
        and isinstance(payload.get("lease_id"), str)
        and bool(_ID.fullmatch(payload["lease_id"])),
        "v13_state_document_invalid",
    )
    expected = json.loads(_envelope(key, payload, b"lfl.task-lease-state.v1", eddsa))
    require(expected["signature"] == doc.get("signature"), "v13_state_signature_invalid")
    return payload


def _v13_successor_id(
    prior_lease_id: str, prior_revision: int, intent_digest: str
) -> str:
    """Deterministic successor id bound to the FULL intent digest.

    The id alone never mints a second successor: uniqueness is enforced by
    the signed one-slot ledger (one record per prior lease). Two different
    intents yield different digests and therefore different ids — and the
    ledger turns the later one into a HOLD instead of a parallel successor.
    """
    material = canonical(
        {
            "prior_lease_id": prior_lease_id,
            "prior_revision": prior_revision,
            "intent_digest": intent_digest,
        }
    )
    return "lease-" + hashlib.sha256(material).hexdigest()[:32]

# --- V13 successor uniqueness ledger + issuance gate (P1-3/P1-4/P2-1) --------

_V13_SUCCESSOR_SCHEMA = "lfl.v13-successor-binding/v1"
_V13_REAL_ISSUANCE_MARKER = "v13-real-issuance-enabled"

_SUCCESSOR_IDENTITY_FIELDS = (
    "schema",
    "lease_id",
    "goal_id",
    "task_id",
    "owner_session_id",
    "agent_id",
    "lane_id",
    "revision",
    "authority_epoch",
    "parent_lease_id",
    "resources",
)


def _v13_successor_identity_view(payload: dict[str, Any]) -> dict[str, Any]:
    """Time-free identity projection of one successor lease payload."""
    return {field: payload.get(field) for field in _SUCCESSOR_IDENTITY_FIELDS}


def _v13_intent_digest(kind: str, successor_identity: dict[str, Any]) -> str:
    """Digest of the FULL successor intent identity.

    Binds kind (renewal / REWORK / RESUME), goal, target task, owner, agent,
    lane, revision, authority epoch and the exact resources — so two
    different intents over the same prior lease can never share one
    successor slot, and a replayed different intent is a HOLD instead of a
    second live successor (double authority).
    """
    material = canonical(
        {
            "kind": kind,
            "goal_id": successor_identity["goal_id"],
            "task_id": successor_identity["task_id"],
            "owner_session_id": successor_identity["owner_session_id"],
            "agent_id": successor_identity["agent_id"],
            "lane_id": successor_identity["lane_id"],
            "revision": successor_identity["revision"],
            "authority_epoch": successor_identity["authority_epoch"],
            "resources": successor_identity["resources"],
        }
    )
    return hashlib.sha256(material).hexdigest()


def _v13_successor_ledger_path(prior_lease_id: str) -> Path:
    return _BASE / "v13-successors" / f"{prior_lease_id}.json"


def _v13_read_successor_ledger(
    prior_lease_id: str, key: Any, eddsa: Any
) -> dict[str, Any] | None:
    """Read and re-verify one signed successor-uniqueness record.

    Returns None when the record is absent; any parse/shape/signature
    failure raises ``v13_successor_ledger_corrupt`` so callers fail closed
    instead of trusting a tampered slot.
    """
    try:
        raw = _read_owned(
            _v13_successor_ledger_path(prior_lease_id), mode_private=False
        )
    except (OSError, IssuerHoldError):
        return None
    try:
        doc = json.loads(raw)
        payload = doc["payload"]
        ok = (
            isinstance(payload, dict)
            and payload.get("schema") == _V13_SUCCESSOR_SCHEMA
            and payload.get("prior_lease_id") == prior_lease_id
            and isinstance(payload.get("intent_digest"), str)
            and bool(_HEX64.fullmatch(payload["intent_digest"]))
            and isinstance(payload.get("successor_id"), str)
            and bool(_ID.fullmatch(payload["successor_id"]))
        )
        require(ok, "v13_successor_ledger_corrupt")
        expected = json.loads(
            _envelope(key, payload, b"lfl.v13-successor-binding.v1", eddsa)
        )
        require(
            expected["signature"] == doc.get("signature"),
            "v13_successor_ledger_corrupt",
        )
        return payload
    except (ValueError, KeyError, TypeError) as exc:
        raise IssuerHoldError("v13_successor_ledger_corrupt") from exc


def _v13_claim_successor_ledger(
    prior_lease_id: str,
    prior_revision: int,
    intent_digest: str,
    successor_id: str,
    key: Any,
    eddsa: Any,
) -> dict[str, Any] | None:
    """Atomically claim the ONE successor slot of a prior lease.

    Writes our signed record with O_EXCL semantics; returns the incumbent
    record when the slot was already claimed (the caller converges with it
    or holds), else None. The first legal intent wins; a different later
    intent is never minted as a second successor.
    """
    payload = {
        "schema": _V13_SUCCESSOR_SCHEMA,
        "prior_lease_id": prior_lease_id,
        "prior_revision": int(prior_revision),
        "intent_digest": intent_digest,
        "successor_id": successor_id,
    }
    doc = _envelope(key, payload, b"lfl.v13-successor-binding.v1", eddsa)
    ledger = _v13_successor_ledger_path(prior_lease_id)
    directory = ledger.parent
    with contextlib.suppress(FileExistsError):
        directory.mkdir(mode=0o755)
    _sync_parent_directory(directory)
    try:
        _create(ledger, doc, 0o644)
    except FileExistsError:
        return _v13_read_successor_ledger(prior_lease_id, key, eddsa)
    _audit("v13_successor_slot_claimed", successor_id, prior_lease_id)
    return None


def _v13_repair_state_document(successor_id: str, state_doc: bytes) -> None:
    """Durably publish a re-signed state document (crash-window repair)."""
    state_path = _BASE / "states" / f"{successor_id}.json"
    temporary = state_path.with_name(state_path.name + ".v13-repair-tmp")
    fd = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644
    )
    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            written = stream.write(state_doc)
            require(written == len(state_doc), "issuer_write_incomplete")
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.close(fd)
    try:
        _replace_state_durable(temporary, state_path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _v13_verify_successor_pair(
    successor_id: str, key: Any, eddsa: Any
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Re-verify the FULL successor pair (lease + state) from disk.

    Returns ``(lease_payload, state_payload)``. A None lease payload means
    the crash happened before the lease document existed; the caller
    re-signs the whole pair (deterministic Ed25519 keeps the bytes
    identical). A present-but-unverifiable lease is FOREIGN OR CORRUPT and
    raises — never overwritten. A missing/unverifiable state document
    (crash between the two _create calls, P2-1) is repaired here by
    re-signing the verified lease payload.
    """
    try:
        lease_raw = _read_owned(
            _BASE / "leases" / f"{successor_id}.json", mode_private=False
        )
    except (OSError, IssuerHoldError):
        return None, None
    lease_payload = _v13_verify_lease_document(lease_raw, key, eddsa)
    require(
        lease_payload.get("lease_id") == successor_id,
        "v13_successor_pair_mismatch",
    )
    try:
        state_raw = _read_owned(
            _BASE / "states" / f"{successor_id}.json", mode_private=False
        )
        state_payload = _v13_verify_state_document(state_raw, key, eddsa)
    except (OSError, IssuerHoldError):
        _lease_doc, state_doc, _ident = _v13_sign_lease_pair(lease_payload, key, eddsa)
        _v13_repair_state_document(successor_id, state_doc)
        state_raw = _read_owned(
            _BASE / "states" / f"{successor_id}.json", mode_private=False
        )
        state_payload = _v13_verify_state_document(state_raw, key, eddsa)
    require(
        state_payload.get("lease_id") == successor_id
        and state_payload.get("lease_sha256")
        == hashlib.sha256(canonical(lease_payload)).hexdigest(),
        "v13_successor_pair_mismatch",
    )
    return lease_payload, state_payload


def _v13_fresh_state_payload(
    lease_id: str, key: Any, eddsa: Any
) -> dict[str, Any]:
    """Re-read and RE-VERIFY the durable prior state inside the lock.

    A bare ``json.loads`` of the on-disk file is not a CAS: the fresh bytes
    must pass the issuer signature check before they may be compared with
    the cryptographically verified prior_state document.
    """
    raw = _read_owned(_BASE / "states" / f"{lease_id}.json", mode_private=False)
    return _v13_verify_state_document(raw, key, eddsa)


def _v13_issuance_gate_state(path: Path) -> str:
    """Classify one real-issuance enablement marker, fail-closed.

    The ONLY accepted state is a regular, non-symlink, issuer-uid-owned
    file with no group/other write bits, created by the trusted Host
    install. Anything else (missing, wrong type, foreign owner, writable
    by group/other) is a rejection. Production keeps the default OFF.
    """
    try:
        info = path.lstat()
    except OSError:
        return "missing"
    if stat.S_ISLNK(info.st_mode):
        return "symlink"
    if not stat.S_ISREG(info.st_mode):
        return "not_regular"
    if info.st_uid != _ISSUER_UID:
        return "not_issuer_owned"
    if info.st_mode & 0o022:
        return "group_other_writable"
    return "enabled"


def _v13_real_issuance_enabled() -> bool:
    """Real V13 issuance (renew-v13 / recovery-v13) is OFF by default.

    Distinct from the runtime shadow-probe observation marker: this gate
    guards actual signing with the installed root key and can only be
    enabled by the trusted Host installation, never by this repo or a
    model-controlled process.
    """
    return (
        _v13_issuance_gate_state(_BASE / _V13_REAL_ISSUANCE_MARKER) == "enabled"
    )


def _v13_publish_binding(owner_session_id: str, lease_id: str) -> None:
    """Publish the session binding that makes one lease discoverable.

    The binding payload is fully determined by (session, lease id), so an
    existing identical file from an interrupted prior call is equivalent
    to a fresh write: re-publication is idempotent by construction.
    """
    digest = hashlib.sha256(owner_session_id.encode("utf-8")).hexdigest()
    binding_dir = _BASE / "bindings" / digest
    with contextlib.suppress(FileExistsError):
        binding_dir.mkdir(mode=0o755)
    _publish_binding_directory(binding_dir)
    with contextlib.suppress(FileExistsError):
        _create(
            binding_dir / f"{lease_id}.json",
            canonical(
                {
                    "schema": "lfl.task-session-binding/v1",
                    "owner_session_id": owner_session_id,
                    "lease_id": lease_id,
                }
            ),
            0o644,
        )


def _v13_revoke_prior(prior: dict[str, Any], document: bytes, key: Any, eddsa: Any) -> None:
    """Durably swap the prior lease state to revoked (irreversible)."""
    revoked_doc, _revoked_id = revoked_state(document, key, eddsa)
    state_path = _BASE / "states" / f"{prior['lease_id']}.json"
    temporary = state_path.with_name(state_path.name + ".v13-renew-tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            written = stream.write(revoked_doc)
            require(written == len(revoked_doc), "issuer_write_incomplete")
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.close(fd)
    try:
        _replace_state_durable(temporary, state_path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _v13_existing_successor_owner(lease_id: str, key: Any, eddsa: Any) -> str | None:
    """Cryptographically verify an existing successor lease; return its owner.

    Idempotent convergence must never trust a bare filename: the on-disk
    successor document is re-verified against the issuer key, and only a
    validly-signed, well-formed owner_session_id may be converged with. Any
    read, parse, signature or shape failure returns None so callers fail
    closed instead of publishing a cross-owner binding.
    """
    try:
        document = _read_owned(_BASE / "leases" / f"{lease_id}.json", mode_private=False)
    except (OSError, IssuerHoldError):
        return None
    try:
        payload = _v13_verify_lease_document(document, key, eddsa)
    except IssuerHoldError:
        return None
    owner = payload.get("owner_session_id")
    if not isinstance(owner, str) or not _ID.fullmatch(owner):
        return None
    return owner


# --- Root authorization records + the single root-cap chokepoint ------------


def _roots_directory() -> Path:
    return _BASE / "roots"


def _require_roots_directory() -> Path:
    directory = _roots_directory()
    info = directory.lstat()
    require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == _ISSUER_UID
        and info.st_mode & 0o022 == 0,
        "issuer_root_dir_untrusted",
    )
    return directory


def _root_identity(payload: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        payload["goal_id"],
        payload["task_id"],
        payload["lane_id"],
        payload["owner_session_id"],
    )


def _verify_root_document(document: bytes | str, key: Any, eddsa: Any) -> dict[str, Any]:
    """Parse and cryptographically verify one root-authorization envelope."""
    try:
        doc = json.loads(document)
        payload = doc["payload"]
    except (ValueError, KeyError, TypeError) as exc:
        raise IssuerHoldError("root_document_invalid") from exc
    require(
        isinstance(payload, dict)
        and payload.get("schema") == _ROOT_SCHEMA
        and isinstance(payload.get("root_id"), str)
        and bool(_ID.fullmatch(payload["root_id"])),
        "root_document_invalid",
    )
    expected = json.loads(_envelope(key, payload, _ROOT_DOMAIN, eddsa))
    require(expected["signature"] == doc.get("signature"), "root_signature_invalid")
    return payload


def _root_records_for_identity(
    identity: tuple[str, str, str, str], key: Any, eddsa: Any
) -> list[dict[str, Any]]:
    """Every signed root record of one identity (live or expired), fail-closed.

    An absent roots directory means no identity is capped yet, which keeps the
    legacy Host behaviour untouched. A present directory is trusted only when it
    is issuer-owned and not group/other writable, and EVERY file inside must be
    a verifiable signed root document: an unreadable or unverifiable record is a
    HOLD, never a silently ignored cap.
    """
    directory = _roots_directory()
    if not os.path.lexists(directory):
        return []
    _require_roots_directory()
    files = sorted(directory.iterdir())
    require(len(files) <= _ROOT_MAX_FILES, "issuer_roots_unavailable")
    records: list[dict[str, Any]] = []
    for path in files:
        require(
            path.suffix == ".json" and bool(_ID.fullmatch(path.stem)),
            "issuer_root_file_invalid",
        )
        payload = _verify_root_document(
            _read_owned(path, mode_private=False), key, eddsa
        )
        require(payload["root_id"] == path.stem, "issuer_root_file_invalid")
        if _root_identity(payload) == identity:
            records.append(payload)
    return records


def _enforce_root_window(
    lease: dict[str, Any], *, key: Any, eddsa: Any, now: datetime
) -> None:
    """THE single root-cap chokepoint for issuance, renewal and recovery.

    Called at every point that mints a lease window. No root record for the
    identity keeps legacy behaviour; once any root record exists the identity is
    capped: at most one live root may be in force, the minted lease may never
    outlive it, and an expired root stops issuance and renewal (fail-closed —
    never a silent fresh 8h lease past the root window). The window is REJECTED
    when exceeded, never clamped to the root deadline.
    """
    records = _root_records_for_identity(_root_identity(lease), key, eddsa)
    if not records:
        return
    live = [
        record
        for record in records
        if _utc(record["issued_at"]) <= now < _utc(record["not_after"])
    ]
    require(len(live) <= 1, "root_ambiguous")
    require(live, "root_authorization_expired")
    require(
        _utc(lease["expires_at"]) <= _utc(live[0]["not_after"]),
        "root_window_exceeded",
    )


def _active_lease_ids(
    owner_session_id: str, now: datetime, key: Any, eddsa: Any
) -> set[str]:
    """Every currently VALID lease of one owner, re-verified from disk.

    This is the dual-lease guard: one identity may never end up with two
    concurrently valid leases. A lease counts only when its own documents verify
    AND bind to each other AND its state is active and unexpired - the exact
    condition under which the runtime would accept it. Anything that cannot be
    proven valid (missing, drifted or unverifiable state, foreign filename) is
    NOT a second authority: the runtime refuses such a lease too, and the
    issuer's own crash-window repair / CAS-HOLD paths must stay convergent
    instead of deadlocking on a guard that cannot read a half-written pair.
    """
    directory = _BASE / "leases"
    if not os.path.lexists(directory):
        return set()
    files = sorted(path for path in directory.iterdir() if path.suffix == ".json")
    require(len(files) <= _ROOT_MAX_LEASES, "issuer_leases_unavailable")
    active: set[str] = set()
    for path in files:
        try:
            raw = _read_owned(path, mode_private=False)
            payload = _v13_verify_lease_document(raw, key, eddsa)
            if payload.get("owner_session_id") != owner_session_id:
                continue
            state = _v13_verify_state_document(
                _read_owned(_BASE / "states" / path.name, mode_private=False),
                key,
                eddsa,
            )
            valid = (
                payload["lease_id"] == path.stem
                and state.get("lease_id") == payload["lease_id"]
                and state.get("lease_sha256")
                == hashlib.sha256(canonical(payload)).hexdigest()
                and state.get("status") == "active"
                and _utc(payload["expires_at"]) > now
            )
        except (OSError, IssuerHoldError, ValueError, KeyError, TypeError):
            continue
        if valid:
            active.add(payload["lease_id"])
    return active


def _check_root_request(request: dict[str, Any], now: datetime) -> None:
    require(
        set(request)
        == {
            "schema",
            "request_id",
            "created_at",
            "goal_id",
            "task_id",
            "lane_id",
            "owner_session_id",
            "agent_id",
            "term_seconds",
            "large_task",
        }
        and request["schema"] == _ROOT_REQUEST_SCHEMA
        and isinstance(request["request_id"], str)
        and bool(_ID.fullmatch(request["request_id"]))
        and all(
            isinstance(request[field], str) and bool(_ID.fullmatch(request[field]))
            for field in (
                "goal_id",
                "task_id",
                "lane_id",
                "owner_session_id",
                "agent_id",
            )
        )
        and type(request["large_task"]) is bool
        and type(request["term_seconds"]) is int,
        "root_request_schema_invalid",
    )
    require(
        timedelta(seconds=-60)
        <= now - _utc(request["created_at"])
        <= timedelta(minutes=30),
        "root_request_stale",
    )
    term = request["term_seconds"]
    require(1 <= term <= _ROOT_MAX_TERM, "root_term_exceeds_hard_cap")
    require(
        term <= _ROOT_DEFAULT_TERM or request["large_task"],
        "root_term_requires_large_task",
    )


def _owner_root_confirm(request: dict[str, Any], digest: str) -> bool:
    # stdin carries the untrusted request; only a real local controlling
    # terminal may authorize a LONG-TERM root grant. No --yes, no Web approval.
    with open("/dev/tty", encoding="utf-8") as terminal_in, open(
        "/dev/tty", "w", encoding="utf-8"
    ) as terminal_out:
        require(
            terminal_in.isatty() and terminal_out.isatty(),
            "root_request_owner_tty_required",
        )
        terminal_out.write(
            "\nReview ONE long-term ROOT authorization (bounds every lease of this "
            "identity; no push/merge/release):\n"
            + json.dumps(request, ensure_ascii=True, indent=2, sort_keys=True)
            + f"\nSHA256: {digest}\nType APPROVE {digest[:12]} to authorize: "
        )
        terminal_out.flush()
        return terminal_in.readline(128).strip() == f"APPROVE {digest[:12]}"


def _issue_root_request(
    raw: bytes,
    digest: str,
    key: Any,
    eddsa: Any,
    *,
    confirm: Callable[[dict[str, Any], str], bool] = _owner_root_confirm,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Publish one Owner-approved root authorization for one exact identity."""
    require(
        0 < len(raw) <= 65536
        and bool(re.fullmatch(r"[0-9a-f]{64}", digest))
        and hashlib.sha256(raw).hexdigest() == digest,
        "root_request_digest_mismatch",
    )
    request = json.loads(raw)
    require(
        isinstance(request, dict) and raw == canonical(request) + b"\n",
        "root_request_encoding_invalid",
    )
    _check_root_request(request, clock())
    require(confirm(request, digest), "root_request_owner_declined")
    now = clock()
    _check_root_request(request, now)
    identity = (
        request["goal_id"],
        request["task_id"],
        request["lane_id"],
        request["owner_session_id"],
    )
    with _session_issue_lock(request["owner_session_id"]):
        records = _root_records_for_identity(identity, key, eddsa)
        live = [
            record
            for record in records
            if _utc(record["issued_at"]) <= now < _utc(record["not_after"])
        ]
        require(len(live) <= 1, "root_ambiguous")
        require(not live, "root_already_in_force")
        root_id = "root-" + secrets.token_hex(16)
        payload = {
            "schema": _ROOT_SCHEMA,
            "root_id": root_id,
            "goal_id": request["goal_id"],
            "task_id": request["task_id"],
            "lane_id": request["lane_id"],
            "owner_session_id": request["owner_session_id"],
            "agent_id": request["agent_id"],
            "issued_at": now.isoformat(),
            "not_after": (
                now + timedelta(seconds=request["term_seconds"])
            ).isoformat(),
            "term_seconds": request["term_seconds"],
            "large_task": request["large_task"],
            "authority_epoch": 1,
            "revision": 1,
            "request_sha256": digest,
        }
        document = _envelope(key, payload, _ROOT_DOMAIN, eddsa)
        directory = _roots_directory()
        with contextlib.suppress(FileExistsError):
            directory.mkdir(mode=0o755)
        _require_roots_directory()
        _create(directory / f"{root_id}.json", document, 0o644)
        _audit("root_authorization_published", root_id, request["request_id"])
        return {
            "decision": "SIGNED",
            "root_id": root_id,
            "not_after": payload["not_after"],
            "term_seconds": payload["term_seconds"],
        }


def renew_lease_v13_candidate(
    prior_lease_document: bytes,
    prior_state_document: bytes,
    key: Any,
    eddsa: Any,
    *,
    now: datetime,
    ttl_seconds: int,
) -> dict[str, Any]:
    """Renew one exact active lease: revoke-then-replace, identity pinned.

    Candidate real issuance for the approved V13 §4.3 short-lease renewal.
    Every identity and scope field of the verified prior lease is carried
    over verbatim; only the revision advances and the window moves. An
    expired prior lease never renews here (owner recovery path instead)
    and a revoked one stays revoked (irreversible).
    """
    clock = now
    require(clock.tzinfo is not None and clock.utcoffset() is not None, "approval_time_invalid")
    clock = clock.astimezone(UTC)
    if (
        not isinstance(ttl_seconds, int)
        or isinstance(ttl_seconds, bool)
        or not 1 <= ttl_seconds <= _LANE_MAX_TTL
    ):
        return {"decision": "HOLD", "reason_code": "renewal_ttl_invalid"}
    try:
        prior = _v13_verify_lease_document(prior_lease_document, key, eddsa)
        prior_state = _v13_verify_state_document(prior_state_document, key, eddsa)
    except IssuerHoldError as exc:
        return {"decision": "HOLD", "reason_code": str(exc)}
    if prior_state.get("lease_id") != prior["lease_id"]:
        return {"decision": "HOLD", "reason_code": "renewal_state_document_invalid"}
    if prior_state.get("lease_sha256") != hashlib.sha256(canonical(prior)).hexdigest():
        return {"decision": "HOLD", "reason_code": "renewal_state_document_invalid"}
    # Build the deterministic successor identity OUTSIDE the lock. The
    # intent digest pins the FULL carried-over identity with the renewal
    # kind — not just the prior lease id — so two different intents can
    # never share one successor slot.
    tentative = dict(prior)
    tentative["revision"] = int(prior["revision"]) + 1
    intent_digest = _v13_intent_digest("renewal", tentative)
    successor_id = _v13_successor_id(
        prior["lease_id"], prior["revision"], intent_digest
    )
    tentative["lease_id"] = successor_id
    with _session_issue_lock(prior["owner_session_id"]):
        incumbent = _v13_read_successor_ledger(prior["lease_id"], key, eddsa)
        if incumbent is not None:
            # One successor slot per prior lease: a different legal intent
            # (e.g. a recovery draft over the same prior) is a HOLD, never
            # a parallel live successor.
            if incumbent["intent_digest"] != intent_digest:
                return {"decision": "HOLD", "reason_code": "renewal_intent_conflict"}
            if incumbent["successor_id"] != successor_id:
                return {"decision": "HOLD", "reason_code": "renewal_ledger_mismatch"}
        else:
            if prior_state.get("status") == "revoked":
                return {"decision": "HOLD", "reason_code": "renewal_lease_revoked"}
            if prior_state.get("status") != "active":
                return {"decision": "HOLD", "reason_code": "renewal_state_invalid"}
            if _utc(prior["expires_at"]) <= clock:
                return {"decision": "HOLD", "reason_code": "renewal_lease_expired"}
            # Exact CAS inside the lock (P1-2): the fresh on-disk state is
            # re-read AND re-verified against the issuer signature, then
            # compared as a whole with the verified prior_state document.
            fresh = _v13_fresh_state_payload(prior["lease_id"], key, eddsa)
            if fresh != prior_state:
                raise IssuerHoldError("renewal_state_changed_under_lock")
            _v13_claim_successor_ledger(
                prior["lease_id"], prior["revision"], intent_digest, successor_id,
                key, eddsa,
            )
        # One deterministic convergence path: make the successor pair
        # complete (mint, or P2-1 crash-window repair), revoke the prior
        # while still verifiably active, publish the binding last — a crash
        # before publication leaves a convergent replay, never a double
        # discoverable authority.
        verified_lease, _verified_state = _v13_verify_successor_pair(
            successor_id, key, eddsa
        )
        if verified_lease is None:
            # Dual-lease guard, evaluated AFTER the pinned ledger / state-CAS
            # refusals so those named HOLDs stay authoritative: apart from the
            # prior being renewed and this deterministic successor, the identity
            # may hold no other concurrently valid lease.
            if _active_lease_ids(prior["owner_session_id"], clock, key, eddsa) - {
                prior["lease_id"],
                successor_id,
            }:
                return {"decision": "HOLD", "reason_code": "issuer_identity_dual_lease"}
            successor = dict(tentative)
            successor["lease_id"] = successor_id
            successor["issued_at"] = clock.isoformat()
            successor["expires_at"] = (
                clock + timedelta(seconds=ttl_seconds)
            ).isoformat()
            try:
                _enforce_root_window(successor, key=key, eddsa=eddsa, now=clock)
            except IssuerHoldError as exc:
                return {"decision": "HOLD", "reason_code": str(exc)}
            lease_doc, state_doc, ident = _v13_sign_lease_pair(successor, key, eddsa)
            require(ident == successor_id, "v13_successor_identity_invalid")
            _create(_BASE / "leases" / f"{ident}.json", lease_doc, 0o644)
            _create(_BASE / "states" / f"{ident}.json", state_doc, 0o644)
            _audit("v13_renew_intent", ident, prior["lease_id"])
        elif _v13_successor_identity_view(verified_lease) != _v13_successor_identity_view(
            tentative
        ):
            return {"decision": "HOLD", "reason_code": "renewal_successor_mismatch"}
        fresh = _v13_fresh_state_payload(prior["lease_id"], key, eddsa)
        if fresh.get("status") == "active":
            if fresh != prior_state:
                return {"decision": "HOLD", "reason_code": "renewal_state_invalid"}
            _v13_revoke_prior(prior, prior_lease_document, key, eddsa)
        elif fresh.get("status") != "revoked":
            return {"decision": "HOLD", "reason_code": "renewal_state_invalid"}
        # Post-condition: once the prior is revoked this identity must hold
        # exactly ONE valid lease - the published successor. Anything else is
        # an ambiguous double authority, never a silently published binding.
        if _active_lease_ids(prior["owner_session_id"], clock, key, eddsa) != {
            successor_id
        }:
            return {"decision": "HOLD", "reason_code": "issuer_identity_dual_lease"}
        _v13_publish_binding(prior["owner_session_id"], successor_id)
        _audit("v13_renew_published", successor_id, prior["lease_id"])
        return {
            "decision": "SIGNED",
            "lease_id": successor_id,
            "renewed_from": prior["lease_id"],
            # Idempotent means nothing was freshly minted this call: the
            # successor pair already existed under the pinned intent.
            "idempotent": incumbent is not None or verified_lease is not None,
        }


def issue_v13_recovery(
    facts: dict[str, Any],
    request: dict[str, Any],
    key: Any,
    eddsa: Any,
    *,
    now: datetime,
) -> dict[str, Any]:
    """Issue a real recovery (REWORK/RESUME) lease for a validated plan.

    The pure plan ``v13_shadow_recovery_plan`` stays the single decision
    point. This function adds what the plan deliberately does not inspect:
    the exact prior lease/state documents are verified cryptographically,
    the declared prior state must match reality, workspace owner
    eligibility is re-checked against the registered lane worktree, scope
    is pinned to the verified prior resources, and publication is atomic
    under the per-session issuer lock.
    """
    plan = v13_shadow_recovery_plan(facts, request, now=now)
    if plan.get("decision") != "PLAN_OK":
        return plan
    clock = now.astimezone(UTC)
    prior_lease_bytes = facts.get("prior_lease_document")
    prior_state_bytes = facts.get("prior_state_document")
    if not isinstance(prior_lease_bytes, (bytes, str)):
        return {"decision": "HOLD", "reason_code": "v13_lease_document_invalid"}
    if not isinstance(prior_state_bytes, (bytes, str)):
        return {"decision": "HOLD", "reason_code": "v13_state_document_invalid"}
    try:
        prior = _v13_verify_lease_document(prior_lease_bytes, key, eddsa)
        prior_state = _v13_verify_state_document(prior_state_bytes, key, eddsa)
    except IssuerHoldError as exc:
        return {"decision": "HOLD", "reason_code": str(exc)}
    if prior_state.get("lease_id") != prior["lease_id"]:
        return {"decision": "HOLD", "reason_code": "recovery_prior_lease_mismatch"}
    # P1-1: the recovery request must be bound to the SIGNED prior identity.
    # A stale request (or one aimed at a different lane) may never mint a
    # successor lease under a different owner or lane than the verified
    # prior documents pin.
    if prior.get("owner_session_id") != request.get("owner_session_id"):
        return {"decision": "HOLD", "reason_code": "recovery_prior_owner_mismatch"}
    if prior.get("lane_id") != request.get("lane_id"):
        return {"decision": "HOLD", "reason_code": "recovery_prior_lane_mismatch"}
    declared = facts.get("prior_lease_state")
    if declared == "revoked":
        actual_active = False
        actual_matches = prior_state.get("status") == "revoked"
    else:  # declared == "expired" (the plan only accepts these two)
        actual_active = prior_state.get("status") == "active" and _utc(
            prior["expires_at"]
        ) > clock
        actual_matches = _utc(prior["expires_at"]) <= clock
    if not actual_matches:
        return {"decision": "HOLD", "reason_code": "recovery_prior_lease_state_mismatch"}
    if actual_active:
        return {"decision": "HOLD", "reason_code": "recovery_prior_lease_still_active"}
    lane = facts.get("lane") or {}
    worktree = lane.get("worktree")
    dev_verbs = {"read", "write", "create", "rename", "build", "git_commit"}
    projects = [
        resource
        for resource in prior.get("resources") or ()
        if isinstance(resource, dict) and resource.get("kind") == "project"
    ]
    if (
        not isinstance(worktree, str)
        or not worktree
        or os.path.realpath(worktree) != worktree
        or not any(
            resource.get("identity") == worktree
            and dev_verbs.issubset(set(resource.get("verbs") or ()))
            for resource in projects
        )
    ):
        return {"decision": "HOLD", "reason_code": "recovery_workspace_owner_ineligible"}
    # Successor identity is pinned OUTSIDE the lock to the FULL intent
    # (recovery kind + target task + owner/agent/lane/epoch/resources).
    tentative = {
        "schema": "lfl.task-capability-lease/v1",
        "goal_id": plan["plan"]["goal_id"],
        "task_id": plan["plan"]["task_id"],
        "owner_session_id": request["owner_session_id"],
        "agent_id": prior["agent_id"],
        "lane_id": request["lane_id"],
        "revision": int(prior["revision"]) + 1,
        "authority_epoch": prior["authority_epoch"],
        "parent_lease_id": None,
        "resources": prior["resources"],
    }
    intent_digest = _v13_intent_digest(str(request["recovery_kind"]), tentative)
    successor_id = _v13_successor_id(
        prior["lease_id"], prior["revision"], intent_digest
    )
    tentative["lease_id"] = successor_id
    with _session_issue_lock(request["owner_session_id"]):
        incumbent = _v13_read_successor_ledger(prior["lease_id"], key, eddsa)
        if incumbent is not None:
            # One successor slot per prior lease: a different legal intent
            # is a HOLD, never a second live successor (double authority).
            if incumbent["intent_digest"] != intent_digest:
                return {"decision": "HOLD", "reason_code": "recovery_intent_conflict"}
            if incumbent["successor_id"] != successor_id:
                return {"decision": "HOLD", "reason_code": "recovery_ledger_mismatch"}
        else:
            # P1-2 exact CAS inside the publication lock: the fresh on-disk
            # state is re-read AND re-verified against the issuer signature,
            # then compared as a WHOLE with the verified prior_state. A
            # concurrent revoke, a rewritten/re-signed state document, or
            # any other drift is a HOLD, never a successor over a moved
            # baseline.
            fresh = _v13_fresh_state_payload(prior["lease_id"], key, eddsa)
            if fresh != prior_state:
                return {
                    "decision": "HOLD",
                    "reason_code": "recovery_prior_lease_state_mismatch",
                }
            if fresh.get("status") == "active" and _utc(prior["expires_at"]) > clock:
                # Keep the CLI JSON contract: a HOLD is a returned dict, not
                # an escaping exception that would bypass the result printer.
                return {"decision": "HOLD", "reason_code": "recovery_prior_lease_still_active"}
            _v13_claim_successor_ledger(
                prior["lease_id"], prior["revision"], intent_digest, successor_id,
                key, eddsa,
            )
        # One deterministic convergence path: complete the successor pair
        # (mint, or P2-1 crash-window repair), then publish the binding.
        # The expired/revoked prior state document is deliberately NOT
        # touched here (P2-2: historical bindings stay for audit; the
        # runtime ignores dead bindings and the V13 install gate owns that
        # confirmation).
        verified_lease, _verified_state = _v13_verify_successor_pair(
            successor_id, key, eddsa
        )
        if verified_lease is None:
            # Dual-lease guard, evaluated AFTER the pinned ledger / state-CAS
            # refusals: a recovery successor may never coexist with any other
            # valid lease of the same identity.
            if _active_lease_ids(request["owner_session_id"], clock, key, eddsa) - {
                successor_id
            }:
                return {"decision": "HOLD", "reason_code": "issuer_identity_dual_lease"}
            successor = dict(tentative)
            successor["lease_id"] = successor_id
            successor["issued_at"] = clock.isoformat()
            successor["expires_at"] = (
                clock + timedelta(seconds=int(request["ttl_seconds"]))
            ).isoformat()
            try:
                _enforce_root_window(successor, key=key, eddsa=eddsa, now=clock)
            except IssuerHoldError as exc:
                return {"decision": "HOLD", "reason_code": str(exc)}
            lease_doc, state_doc, ident = _v13_sign_lease_pair(successor, key, eddsa)
            require(ident == successor_id, "v13_successor_identity_invalid")
            _create(_BASE / "leases" / f"{ident}.json", lease_doc, 0o644)
            _create(_BASE / "states" / f"{ident}.json", state_doc, 0o644)
            _audit("v13_recovery_intent", ident)
        elif _v13_successor_identity_view(verified_lease) != _v13_successor_identity_view(
            tentative
        ):
            return {"decision": "HOLD", "reason_code": "recovery_successor_mismatch"}
        # Post-condition: this identity must hold exactly ONE valid lease -
        # the published recovery successor.
        if _active_lease_ids(request["owner_session_id"], clock, key, eddsa) != {
            successor_id
        }:
            return {"decision": "HOLD", "reason_code": "issuer_identity_dual_lease"}
        _v13_publish_binding(request["owner_session_id"], successor_id)
        _audit("v13_recovery_published", successor_id)
        return {
            "decision": "SIGNED",
            "lease_id": successor_id,
            "idempotent": incumbent is not None or verified_lease is not None,
            "plan": plan["plan"],
        }


if __name__ == "__main__":
    raise SystemExit(main())
