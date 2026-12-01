"""Review-only continuation of an existing signed closing Lane."""
from __future__ import annotations

from dataclasses import dataclass

from llm_loop.core.run_context import current_session_id, current_task_execution
from llm_loop.tools.task_authority import TaskAuthorityError
from llm_loop.tools.task_execution import TaskExecutionError, TrustedTaskExecution


@dataclass(frozen=True)
class ReviewContinuationExecution(TrustedTaskExecution):
    """Preserve the signed identity and all existing effect checks."""

    def authorize_review_tool(self, name: str, args: dict) -> None:
        """A closing Lane can resume Host review, never resume development."""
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
        if name in ("merge_review_start", "verify_receipt_request"):
            if args.get("lane_id") == self.lane_id:
                return
        elif name in ("get_tool_schema", "subagent_result", "escalation_wait"):
            return
        raise TaskExecutionError("task_review_only")

