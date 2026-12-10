"""Host-signed Task Lease activation for an admitted LFL Run.

The model cannot select a lease or inject authority facts. Only an issuer-UID
owned session binding under a root-owned trust anchor may activate a Task.
No binding means legacy execution; a present but invalid binding is HOLD.
"""

from __future__ import annotations

import os
import platform
import subprocess
from collections.abc import Callable
from pathlib import Path

from llm_loop.core.task_capabilities import TaskLeaseClaims
from llm_loop.introspection.goal import GoalStore
from llm_loop.introspection.lane import LaneStore
from llm_loop.introspection.task_store import TaskStore
from llm_loop.tools.task_authority import RootOwnedTaskAuthority, TaskAuthorityError
from llm_loop.tools.task_execution import (
    TaskExecutionError,
    TrustedTaskExecution,
    _task_git_env,
)

_MAC_AUTHORITY = Path("/Library/LFL-TaskHostIssuer/task-authority")
_LINUX_AUTHORITY = Path("/var/lib/lfl-host-issuer/task-authority")


class TaskRuntimeActivationError(RuntimeError):
    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


def _task_lifecycle_validator(
    audit: Path, claims: TaskLeaseClaims,
) -> Callable[[], None]:
    """Check real Goal/Task status at activation AND every physical effect."""
    goal_store = GoalStore(audit)
    task_store = TaskStore(audit)

    def check() -> None:
        try:
            goal = goal_store.get(claims.goal_id)
            task = task_store.get(claims.goal_id, claims.task_id)
        except Exception as exc:  # noqa: BLE001 - corrupted/unavailable ledger denies
            raise TaskExecutionError("task_ledger_unavailable") from exc
        if (
            not goal
            or goal.get("id") != claims.goal_id
            or goal.get("status") != "active"
            or goal.get("session_id") != claims.owner_session_id
        ):
            raise TaskExecutionError("task_goal_inactive_or_mismatch")
        if (
            task is None
            or task.goal_id != claims.goal_id
            or task.task_id != claims.task_id
            or task.status != "in_progress"
        ):
            raise TaskExecutionError("task_not_in_progress")

    return check


def _installed_authority_root() -> Path | None:
    system = platform.system()
    if system == "Darwin":
        return _MAC_AUTHORITY
    if system == "Linux":
        return _LINUX_AUTHORITY
    return None


def _v13_probe_marker_state(path, *, trusted_uid: int = 0) -> str:
    """Classify the shadow-probe observation marker, fail-closed.

    Ownership/shape are actually verified (P1-4): a regular, non-symlink,
    root-owned file with no group/other write bits. A bare ``lexists`` would
    accept ANY file a test or model process managed to drop there.
    ``trusted_uid`` lets tests exercise the accepted state without root;
    production callers keep the default 0.
    """
    import stat

    try:
        info = path.lstat()
    except OSError:
        return "missing"
    if stat.S_ISLNK(info.st_mode):
        return "symlink"
    if not stat.S_ISREG(info.st_mode):
        return "not_regular"
    if info.st_uid != trusted_uid:
        return "not_root_owned"
    if info.st_mode & 0o022:
        return "group_other_writable"
    return "enabled"


def _v13_shadow_probe(claims: TaskLeaseClaims) -> None:
    """Observation-only V13 projection over the REAL verified lease chain.

    Shadow validation only: default OFF. The ONLY activation signal is a
    root-owned marker file (``v13_shadow_probe_enabled``) inside the real
    installed authority root — the same trust boundary that already gates
    lease discovery. An environment variable is NOT a trust boundary (any
    test or model process can set it), so the previous ``LFL_V13_PROJECTION``
    switch was removed (also required by the runtime env-access ratchet).
    This observation marker is SEPARATE from and never equal to the real
    V13 issuance gate (``v13-real-issuance-enabled`` on the issuer side):
    observing never signs. The probe never gates, grants or alters the
    activation verdict — any failure is swallowed so the Host-signed
    decision always stands. Its purpose is to exercise the candidate V13
    shrink-projection against real issuer-signed claims before any formal
    V13 install.
    """
    root = _installed_authority_root()
    if (
        root is None
        or _v13_probe_marker_state(root / "v13_shadow_probe_enabled") != "enabled"
    ):
        return
    try:
        from llm_loop.timekeeping import system_local_now
        from llm_loop.tools.v13_trusted_projection import project_signed_lease

        project_signed_lease(claims, now=system_local_now())
    except Exception:  # noqa: BLE001 - shadow observation must never gate
        return


def resolve_signed_run_workspace(
    *,
    session_id: str,
    workspace_root: str,
    data_dir: str,
    authority_root: Path | None = None,
) -> str:
    """Bind a bound session's Run to the lane worktree its Host lease signed.

    A session without a Host-owned binding keeps ``workspace_root`` exactly as
    the engine resolved it (legacy execution, zero behaviour change). A bound
    session must resolve to the ONE worktree the trusted Lane ledger names for
    the signed lane, and that path must be a writable signed project root;
    anything else is HOLD, never a downgrade to the ambient workspace.

    The path is derived only from the root-owned authority plus the Host Lane
    ledger. No model argument, request field or ambient workspace can select
    it. This function only *proposes* the Run workspace: the unchanged
    ``resolve_task_execution_for_run`` gate re-verifies lane, signature, Git
    CAS and Goal/Task state before any tool or effect exists.
    """
    root = authority_root if authority_root is not None else _installed_authority_root()
    if root is None or not root.exists():
        return workspace_root
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise TaskRuntimeActivationError("task_authority_root_untrusted")
    # An empty staged Host directory grants nothing. Once either anchor
    # exists, losing its counterpart is suspicious: HOLD, never downgrade.
    has_trust = os.path.lexists(root / "trust.json")
    has_bindings = os.path.lexists(root / "bindings")
    if not has_trust and not has_bindings:
        return workspace_root
    if not has_trust or not has_bindings:
        raise TaskRuntimeActivationError("task_authority_bootstrap_incomplete")
    authority = RootOwnedTaskAuthority(root)
    try:
        claims = authority.discover_for_session(session_id)
    except TaskAuthorityError as exc:
        raise TaskRuntimeActivationError(exc.reason_code) from exc
    if claims is None:
        return workspace_root
    if claims.parent_lease_id is not None:
        raise TaskRuntimeActivationError("task_parent_lease_chain_unverified")
    audit = Path(data_dir).expanduser().resolve() / "audit"
    if not audit.is_dir():
        raise TaskRuntimeActivationError("task_lane_audit_unavailable")
    lanes = LaneStore(
        audit,
        lock_strict=True,
        enforce_cross_goal=True,
        repo_root=audit.parent.parent,
    )
    lane = lanes.get(claims.lane_id)
    if (
        not lane
        or lane.get("status") not in ("active", "verifying", "merging")
        or lane.get("goal_id") != claims.goal_id
        or lane.get("owner_session_id") != session_id
        or type(lane.get("version")) is not int
        or not lane.get("head_sha")
    ):
        raise TaskRuntimeActivationError("task_lane_binding_mismatch")
    lane_worktree = lane.get("worktree")
    if (
        not isinstance(lane_worktree, str)
        or not lane_worktree
        or not os.path.isabs(lane_worktree)
        or os.path.realpath(lane_worktree) != lane_worktree
    ):
        raise TaskRuntimeActivationError("task_workspace_invalid")
    if not any(
        resource.kind == "project"
        and resource.identity == lane_worktree
        and "write" in resource.verbs
        for resource in claims.resources
    ):
        raise TaskRuntimeActivationError("task_workspace_not_signed")
    return lane_worktree


def resolve_task_execution_for_run(
    *,
    session_id: str,
    workspace_root: str,
    data_dir: str,
    authority_root: Path | None = None,
) -> TrustedTaskExecution | None:
    """Resolve one real signed lease after Run lease admission, before tools.

    authority_root is a trusted assembler parameter, never a model/tool
    argument. The production lifecycle passes no override.
    """
    root = authority_root if authority_root is not None else _installed_authority_root()
    if root is None or not root.exists():
        return None
    if not root.is_absolute() or os.path.realpath(root) != str(root):
        raise TaskRuntimeActivationError("task_authority_root_untrusted")
    # An empty staged Host directory grants nothing. Once either anchor
    # exists, losing its counterpart is suspicious: HOLD, never downgrade.
    has_trust = os.path.lexists(root / "trust.json")
    has_bindings = os.path.lexists(root / "bindings")
    if not has_trust and not has_bindings:
        return None
    if not has_trust or not has_bindings:
        raise TaskRuntimeActivationError("task_authority_bootstrap_incomplete")
    authority = RootOwnedTaskAuthority(root)
    try:
        claims = authority.discover_for_session(session_id)
    except TaskAuthorityError as exc:
        raise TaskRuntimeActivationError(exc.reason_code) from exc
    if claims is None:
        return None
    if claims.parent_lease_id is not None:
        raise TaskRuntimeActivationError("task_parent_lease_chain_unverified")
    _v13_shadow_probe(claims)
    if (
        not workspace_root
        or not os.path.isabs(workspace_root)
        or os.path.realpath(workspace_root) != workspace_root
    ):
        raise TaskRuntimeActivationError("task_workspace_invalid")
    audit = Path(data_dir).expanduser().resolve() / "audit"
    if not audit.is_dir():
        raise TaskRuntimeActivationError("task_lane_audit_unavailable")
    lanes = LaneStore(
        audit,
        lock_strict=True,
        enforce_cross_goal=True,
        repo_root=audit.parent.parent,
    )
    lane = lanes.get(claims.lane_id)
    if (
        not lane
        or lane.get("status") not in ("active", "verifying", "merging")
        or lane.get("goal_id") != claims.goal_id
        or lane.get("owner_session_id") != session_id
        or lane.get("worktree") != workspace_root
        or type(lane.get("version")) is not int
        or not lane.get("head_sha")
    ):
        raise TaskRuntimeActivationError("task_lane_binding_mismatch")
    if not any(
        resource.kind == "project"
        and resource.identity == workspace_root
        and "write" in resource.verbs
        for resource in claims.resources
    ):
        raise TaskRuntimeActivationError("task_workspace_not_signed")
    # The ledger SHA alone is insufficient: inspect the physical worktree.
    if not os.path.lexists(os.path.join(workspace_root, ".git")):
        raise TaskRuntimeActivationError("task_worktree_git_missing")
    env = _task_git_env()
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_REPLACE_OBJECTS="1",
    )
    try:
        head = subprocess.run(
            ["git", "-C", workspace_root, "rev-parse", "--verify", "HEAD"],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TaskRuntimeActivationError("task_git_head_unavailable") from exc
    if head.returncode != 0 or head.stdout.strip() != lane["head_sha"]:
        raise TaskRuntimeActivationError("task_git_head_cas_conflict")
    validator = _task_lifecycle_validator(audit, claims)
    try:
        validator()
    except TaskExecutionError as exc:
        raise TaskRuntimeActivationError(exc.reason_code) from exc
    from llm_loop.tools.review_continuation import ReviewContinuationExecution

    execution_cls = (
        ReviewContinuationExecution if lane["status"] in ("verifying", "merging")
        else TrustedTaskExecution
    )
    return execution_cls(
        authority=authority,
        lanes=lanes,
        lease_id=claims.lease_id,
        goal_id=claims.goal_id,
        task_id=claims.task_id,
        owner_session_id=claims.owner_session_id,
        agent_id=claims.agent_id,
        lane_id=claims.lane_id,
        revision=claims.revision,
        lane_version=lane["version"],
        expected_head=lane["head_sha"],
        protected_roots=(str(audit), str(root)),
        task_state_validator=validator,
    )
