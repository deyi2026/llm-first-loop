/**
 * V13 task-center recovery projection display contract (read-only).
 *
 * Mirrors `goal_recovery_projection` payloads served by
 * `GET /goals/{goal_id}/recovery-projection`
 * (llm_loop/introspection/task_center_projection.py). Display only: the
 * payload itself declares `authority: display_only_not_signing_or_dispatch_…`,
 * so these helpers must never be used to gate, sign or dispatch anything.
 * Parsing is fail-closed: any shape drift yields `null` instead of a
 * partially-trusted object.
 */

export interface V13RecoveryIntent {
  kind: string;
  note: string;
}

export interface V13GoalRecoveryProjection {
  goal_id: string;
  lane_id: string | null;
  lane_status: string;
  task_counts: Record<string, number>;
  deadlock_class: string;
  recovery: V13RecoveryIntent | null;
  lease_state_source: string;
  authority: string;
  generated_at: string;
}

export const V13_RECOVERY_PROJECTION_DISABLED_DETAIL =
  "recovery_projection_disabled";

export const V13_RECOVERY_AUTHORITY_DECLARATION =
  "display_only_not_signing_or_dispatch_authority";

/** True when the endpoint answered with the default-OFF 503 detail. */
export function isRecoveryProjectionDisabled(payload: unknown): boolean {
  return (
    typeof payload === "object" &&
    payload !== null &&
    (payload as { detail?: unknown }).detail ===
      V13_RECOVERY_PROJECTION_DISABLED_DETAIL
  );
}

function _isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function _plainString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

/** Strict, fail-closed parse of one recovery-projection payload. */
export function parseV13GoalRecoveryProjection(
  payload: unknown,
): V13GoalRecoveryProjection | null {
  if (!_isRecord(payload)) return null;
  const goalId = _plainString(payload.goal_id);
  if (!goalId) return null;
  const laneStatus = _plainString(payload.lane_status);
  const deadlockClass = _plainString(payload.deadlock_class);
  const leaseStateSource = _plainString(payload.lease_state_source);
  const authority = _plainString(payload.authority);
  const generatedAt = _plainString(payload.generated_at);
  if (
    laneStatus === null ||
    deadlockClass === null ||
    leaseStateSource === null ||
    authority === null ||
    generatedAt === null
  ) {
    return null;
  }
  const laneId = payload.lane_id;
  if (laneId !== null && typeof laneId !== "string") return null;
  const rawCounts = payload.task_counts;
  if (!_isRecord(rawCounts)) return null;
  const taskCounts: Record<string, number> = {};
  for (const [key, value] of Object.entries(rawCounts)) {
    if (typeof value !== "number" || !Number.isFinite(value)) return null;
    taskCounts[key] = value;
  }
  const rawRecovery = payload.recovery;
  let recovery: V13RecoveryIntent | null = null;
  if (rawRecovery !== null) {
    if (!_isRecord(rawRecovery)) return null;
    const kind = _plainString(rawRecovery.kind);
    const note = _plainString(rawRecovery.note);
    if (kind === null || note === null) return null;
    recovery = { kind, note };
  }
  return {
    goal_id: goalId,
    lane_id: laneId,
    lane_status: laneStatus,
    task_counts: taskCounts,
    deadlock_class: deadlockClass,
    recovery,
    lease_state_source: leaseStateSource,
    authority,
    generated_at: generatedAt,
  };
}

/**
 * Operator-facing one-line description. Unknown kinds render verbatim
 * (no invented semantics); this text never authorizes an action.
 */
export function describeRecovery(
  projection: V13GoalRecoveryProjection,
): string {
  const recovery = projection.recovery;
  if (recovery === null) {
    return `无恢复挂起（${projection.deadlock_class}）`;
  }
  if (recovery.kind === "REWORK_FROM_VERIFYING") {
    // Keep this text aligned with the Python plan steps
    // (v13_trusted_projection REWORK_STEP_*); display only.
    return (
      "REWORK 挂起：lane verifying + lease 失效，三步正规链可恢复" +
      "（①formal_lane_update_verifying_to_active ②owner_lane_request_new_rework_lease" +
      " ③narrow_rereview_of_revise_unit）；须原属主会话执行"
    );
  }
  if (recovery.kind === "RESUME_AFTER_TASK_DONE") {
    return (
      "任务已完成而 lease 仍绑定：按只读管理/正式交接处理，不降级写权限"
    );
  }
  return `恢复草案：${recovery.kind}`;
}
