/**
 * V13 recovery projection display panel (read-only consumer).
 *
 * Pure presentation over the `goal_recovery_projection` payload contract
 * (webui/src/core/v13RecoveryProjection.ts). This component never fetches,
 * never signs and never dispatches anything: it renders exactly one of the
 * three contract branches (disabled / invalid / projection) and surfaces the
 * payload's own authority declaration verbatim. Display text never
 * authorizes an action.
 */
import {
  describeRecovery,
  isRecoveryProjectionDisabled,
  parseV13GoalRecoveryProjection,
} from "../core/v13RecoveryProjection";

export function V13RecoveryProjectionPanel({ payload }: { payload: unknown }) {
  if (isRecoveryProjectionDisabled(payload)) {
    return (
      <div data-testid="v13-recovery-disabled">
        恢复投影未启用（默认 OFF）。该端点 503 不产生任何授权语义。
      </div>
    );
  }
  const projection = parseV13GoalRecoveryProjection(payload);
  if (projection === null) {
    return (
      <div data-testid="v13-recovery-invalid">
        恢复投影载荷不符合合同（fail-closed 解析为空），已整体丢弃不展示。
      </div>
    );
  }
  const counts = Object.entries(projection.task_counts)
    .map(([key, value]) => `${key}=${value}`)
    .join("、");
  return (
    <div data-testid="v13-recovery-panel">
      <div data-testid="v13-recovery-goal">{projection.goal_id}</div>
      <div data-testid="v13-recovery-lane-status">{projection.lane_status}</div>
      <div data-testid="v13-recovery-deadlock-class">
        {projection.deadlock_class}
      </div>
      <div data-testid="v13-recovery-task-counts">{counts}</div>
      <div data-testid="v13-recovery-recovery-note">
        {describeRecovery(projection)}
      </div>
      <div data-testid="v13-recovery-panel-authority">
        {projection.authority}
      </div>
    </div>
  );
}
