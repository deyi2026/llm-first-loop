"""Review-only continuation of an existing signed closing Lane."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

from llm_loop.core.run_context import current_session_id, current_task_execution
from llm_loop.core.task_capabilities import CapabilityResource
from llm_loop.introspection.lane import _normalize_paths
from llm_loop.introspection.merge_queue import (
    MergeQueueStore,
    check_verify_covers_base,
    load_receipts,
)
from llm_loop.tools.task_authority import TaskAuthorityError
from llm_loop.tools.task_execution import (
    TaskExecutionError,
    TrustedTaskExecution,
    _task_git_env,
)

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_DELIVERY_TOOLS = frozenset({"lane_queue_submit", "lane_queue_confirm"})


def _observe_git(worktree: str, *args: str) -> str:
    env = _task_git_env()
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0")
    try:
        result = subprocess.run(
            ["git", "-C", worktree, *args], env=env, capture_output=True,
            text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise TaskExecutionError("task_delivery_git_unavailable") from exc
    if result.returncode:
        raise TaskExecutionError("task_delivery_git_unavailable")
    return result.stdout if "-z" in args else result.stdout.strip()


@dataclass(frozen=True)
class ReviewContinuationExecution(TrustedTaskExecution):
    """Preserve the signed identity and all existing effect checks."""

    def authorize_review_tool(self, name: str, args: dict) -> MergeQueueStore | None:
        """Resume review and exact Host-approved local delivery, never development."""
        if (
            current_task_execution.get() is not self
            or current_session_id.get() != self.owner_session_id
        ):
            raise TaskExecutionError("task_review_identity_invalid")
        self.task_state_validator()
        try:
            claims = self.authority.discover_for_session(self.owner_session_id)
        except TaskAuthorityError as exc:
            raise TaskExecutionError(exc.reason_code) from exc
        if (
            claims is None
            or claims.lease_id != self.lease_id
            or claims.revision != self.revision
            or claims.owner_session_id != self.owner_session_id
            or claims.agent_id != self.agent_id
            or claims.parent_lease_id is not None
            or claims.lane_id != self.lane_id
            or claims.goal_id != self.goal_id
            or claims.task_id != self.task_id
        ):
            raise TaskExecutionError("task_review_lease_changed")
        lane = self.lanes.get(self.lane_id)
        if (
            not lane or lane.get("status") not in ("verifying", "merging")
            or lane.get("owner_session_id") != self.owner_session_id
            or lane.get("goal_id") != self.goal_id
            or (lane.get("version"), lane.get("head_sha")) != self.git_cas
        ):
            raise TaskExecutionError("task_lane_cas_conflict")
        if name in _DELIVERY_TOOLS:
            if args.get("lane_id") != self.lane_id:
                raise TaskExecutionError("task_review_only")
            return self._authorize_delivery(name, args, lane, claims.resources)
        if name in ("merge_review_start", "verify_receipt_request"):
            if args.get("lane_id") == self.lane_id:
                return
        elif name in ("get_tool_schema", "subagent_result", "escalation_wait"):
            return
        raise TaskExecutionError("task_review_only")

    def _authorize_delivery(
        self, name: str, args: dict, lane: dict, resources: tuple[CapabilityResource, ...],
    ) -> MergeQueueStore:
        """Use the signed Lane's real repo and protected receipt/queue store.

        This grants only the existing queue operations, not Git writes. The
        handler repeats the check and uses this returned store, so model-supplied
        repository overrides cannot redirect an approved receipt.
        """
        worktree = str(lane.get("worktree") or "")
        base = str(lane.get("base_main_sha") or "")
        head = str(lane.get("head_sha") or "")
        branch = str(lane.get("branch") or "")
        paths = _normalize_paths(lane.get("paths"))
        if (
            not os.path.isabs(worktree) or os.path.realpath(worktree) != worktree
            or not any(r.kind == "project" and r.identity == worktree
                       and "write" in r.verbs for r in resources)
            or not _SHA.fullmatch(base) or not _SHA.fullmatch(head)
            or not branch or not paths
            or args.get("repo_root", worktree) != worktree
        ):
            raise TaskExecutionError("task_delivery_identity_invalid")
        store = MergeQueueStore(
            self.lanes._dir, repo_root=worktree, main_ref="refs/heads/main", create=False,
        )
        ref = f"{self.lane_id}:{base[:8]}"
        identity = {
            "lane_id": self.lane_id, "branch": branch, "base_main_sha": base,
            "head_sha": head, "paths": paths, "verify_ref": ref,
        }
        action = args.get("action")
        try:
            if name == "lane_queue_submit":
                if set(args) - (set(identity) | {"repo_root"}):
                    raise TaskExecutionError("task_delivery_identity_invalid")
                if args.get("verify_ref") != ref or any(
                    key in args and args[key] != value for key, value in identity.items()
                ):
                    raise TaskExecutionError("task_delivery_identity_invalid")
            else:
                if (
                    set(args) - {"lane_id", "action", "expected_version", "merge_commit", "repo_root"}
                    or action not in ("confirm", "done")
                    or type(args.get("expected_version")) is not int
                ):
                    raise TaskExecutionError("task_delivery_identity_invalid")
                entry = store.get(self.lane_id)
                expected_status = "ready_for_confirm" if action == "confirm" else "merging"
                if (
                    not entry or entry.get("status") != expected_status
                    or entry.get("version") != args["expected_version"]
                    or any(entry.get(key) != value for key, value in identity.items())
                ):
                    raise TaskExecutionError("task_delivery_queue_cas_conflict")
                if action == "done" and args.get("merge_commit") != head:
                    raise TaskExecutionError("task_delivery_merge_unverified")
                if action == "confirm" and "merge_commit" in args:
                    raise TaskExecutionError("task_delivery_identity_invalid")
            receipts = load_receipts(store.receipts_path)
            receipt = receipts.get(ref, {})
            if (
                receipt.get("scope") != "local_merge"
                or receipt.get("head_sha") != head
                or not str(receipt.get("evidence") or "").startswith(
                    ("host-review:", "host-code-review-reuse:", "host-local-validation:")
                )
                or check_verify_covers_base(identity, receipts)["verdict"] != "pass"
            ):
                raise TaskExecutionError("task_delivery_receipt_invalid")
        except TaskExecutionError:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise TaskExecutionError("task_delivery_store_unavailable") from exc
        if (
            _observe_git(worktree, "rev-parse", "--verify", "HEAD") != head
            or _observe_git(worktree, "rev-parse", "--verify", f"refs/heads/{branch}") != head
            or _observe_git(worktree, "rev-parse", "--verify", "refs/heads/main")
            != (head if action == "done" else base)
            or _observe_git(worktree, "status", "--porcelain")
            or _observe_git(worktree, "merge-base", base, head) != base
        ):
            raise TaskExecutionError("task_delivery_git_cas_conflict")
        changed = _observe_git(worktree, "diff", "--name-only", "--no-renames", "-z", base, head)
        if not changed or not set(changed.split("\0")).difference({""}).issubset(paths):
            raise TaskExecutionError("task_delivery_paths_mismatch")
        return store
