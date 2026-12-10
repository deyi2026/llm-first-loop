import { describe, expect, it } from "vitest";
import {
  V13_RECOVERY_AUTHORITY_DECLARATION,
  V13_RECOVERY_PROJECTION_DISABLED_DETAIL,
  describeRecovery,
  isRecoveryProjectionDisabled,
  parseV13GoalRecoveryProjection,
} from "./core/v13RecoveryProjection";

const validPayload = {
  goal_id: "GOAL-20261206-5f9fcaa8",
  lane_id: "lane-7c2cfa52",
  lane_status: "verifying",
  task_counts: { in_progress: 1, done: 2 },
  deadlock_class: "DEADLOCK_VERIFYING_REWORK_HOLD",
  recovery: { kind: "REWORK_FROM_VERIFYING", note: "" },
  lease_state_source: "caller_supplied_trusted_binding_not_request_payload",
  authority: V13_RECOVERY_AUTHORITY_DECLARATION,
  generated_at: "2026-12-07T10:00:00+08:00",
};

describe("v13 recovery projection display contract", () => {
  it("parses a well-formed payload", () => {
    const p = parseV13GoalRecoveryProjection(validPayload);
    expect(p).not.toBeNull();
    expect(p?.goal_id).toBe("GOAL-20261206-5f9fcaa8");
    expect(p?.task_counts.in_progress).toBe(1);
    expect(p?.recovery?.kind).toBe("REWORK_FROM_VERIFYING");
  });

  it("keeps recovery null when the server reports no hold", () => {
    const p = parseV13GoalRecoveryProjection({
      ...validPayload,
      deadlock_class: "DEADLOCK_UNCLASSIFIED",
      recovery: null,
    });
    expect(p?.recovery).toBeNull();
    expect(p === null ? "" : describeRecovery(p)).toContain("无恢复挂起");
  });

  it("rejects shape drift fail-closed", () => {
    expect(parseV13GoalRecoveryProjection(null)).toBeNull();
    expect(parseV13GoalRecoveryProjection("nope")).toBeNull();
    expect(parseV13GoalRecoveryProjection({ ...validPayload, goal_id: 7 })).toBeNull();
    expect(
      parseV13GoalRecoveryProjection({ ...validPayload, task_counts: [] }),
    ).toBeNull();
    expect(
      parseV13GoalRecoveryProjection({
        ...validPayload,
        task_counts: { done: "2" },
      }),
    ).toBeNull();
    expect(
      parseV13GoalRecoveryProjection({ ...validPayload, recovery: {} }),
    ).toBeNull();
    expect(
      parseV13GoalRecoveryProjection({ ...validPayload, recovery: { kind: 1, note: "" } }),
    ).toBeNull();
    expect(parseV13GoalRecoveryProjection({ ...validPayload, lane_id: 5 })).toBeNull();
    expect(
      parseV13GoalRecoveryProjection({ ...validPayload, generated_at: undefined }),
    ).toBeNull();
  });

  it("recognizes the default-OFF disabled detail", () => {
    expect(
      isRecoveryProjectionDisabled({ detail: V13_RECOVERY_PROJECTION_DISABLED_DETAIL }),
    ).toBe(true);
    expect(isRecoveryProjectionDisabled({ detail: "other" })).toBe(false);
    expect(isRecoveryProjectionDisabled(validPayload)).toBe(false);
    expect(
      parseV13GoalRecoveryProjection({ detail: V13_RECOVERY_PROJECTION_DISABLED_DETAIL }),
    ).toBeNull();
  });

  it("describes the two real deadlock drafts without inventing authority", () => {
    const rework = parseV13GoalRecoveryProjection({
      ...validPayload,
      recovery: { kind: "REWORK_FROM_VERIFYING", note: "" },
    });
    expect(rework === null ? "" : describeRecovery(rework)).toContain(
      "formal_lane_update_verifying_to_active",
    );
    expect(rework === null ? "" : describeRecovery(rework)).toContain(
      "narrow_rereview_of_revise_unit",
    );
    const resume = parseV13GoalRecoveryProjection({
      ...validPayload,
      deadlock_class: "DEADLOCK_TASK_DONE_LEASE_BOUND",
      recovery: { kind: "RESUME_AFTER_TASK_DONE", note: "" },
    });
    expect(resume === null ? "" : describeRecovery(resume)).toContain(
      "不降级写权限",
    );
    const unknown = parseV13GoalRecoveryProjection({
      ...validPayload,
      recovery: { kind: "SOMETHING_NEW", note: "" },
    });
    expect(unknown === null ? "" : describeRecovery(unknown)).toContain(
      "SOMETHING_NEW",
    );
  });
});
