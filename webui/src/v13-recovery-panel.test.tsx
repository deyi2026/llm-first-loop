import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { V13RecoveryProjectionPanel } from "./components/V13RecoveryProjectionPanel";
import {
  V13_RECOVERY_AUTHORITY_DECLARATION,
  V13_RECOVERY_PROJECTION_DISABLED_DETAIL,
} from "./core/v13RecoveryProjection";

afterEach(() => {
  cleanup();
});

const validPayload = {
  goal_id: "GOAL-20261206-5f9fcaa8",
  lane_id: "lane-7c2cfa52",
  lane_status: "verifying",
  task_counts: { open: 1, doing: 1 },
  deadlock_class: "DEADLOCK_VERIFYING_REWORK_HOLD",
  recovery: {
    kind: "REWORK_FROM_VERIFYING",
    note: "lane verifying + lease expired",
  },
  lease_state_source: "issuer_states",
  authority: V13_RECOVERY_AUTHORITY_DECLARATION,
  generated_at: "2026-12-07T10:00:00+08:00",
};

describe("V13RecoveryProjectionPanel", () => {
  it("renders the disabled branch for the default-OFF 503 payload", () => {
    render(
      <V13RecoveryProjectionPanel
        payload={{ detail: V13_RECOVERY_PROJECTION_DISABLED_DETAIL }}
      />,
    );
    expect(screen.getByTestId("v13-recovery-disabled")).toBeInTheDocument();
    expect(screen.queryByTestId("v13-recovery-panel")).toBeNull();
  });

  it("renders the invalid branch and drops shape-drifted payloads", () => {
    render(<V13RecoveryProjectionPanel payload={{ goal_id: 42 }} />);
    expect(screen.getByTestId("v13-recovery-invalid")).toBeInTheDocument();
    expect(screen.queryByTestId("v13-recovery-panel")).toBeNull();
    expect(screen.queryByTestId("v13-recovery-disabled")).toBeNull();
  });

  it("renders a real projection with REWORK guidance and the authority declaration", () => {
    render(<V13RecoveryProjectionPanel payload={validPayload} />);
    expect(screen.getByTestId("v13-recovery-panel")).toBeInTheDocument();
    expect(screen.getByTestId("v13-recovery-goal")).toHaveTextContent(
      "GOAL-20261206-5f9fcaa8",
    );
    expect(screen.getByTestId("v13-recovery-lane-status")).toHaveTextContent(
      "verifying",
    );
    expect(
      screen.getByTestId("v13-recovery-deadlock-class"),
    ).toHaveTextContent("DEADLOCK_VERIFYING_REWORK_HOLD");
    expect(screen.getByTestId("v13-recovery-task-counts")).toHaveTextContent(
      "open=1",
    );
    expect(screen.getByTestId("v13-recovery-recovery-note")).toHaveTextContent(
      "REWORK 挂起",
    );
    expect(
      screen.getByTestId("v13-recovery-panel-authority"),
    ).toHaveTextContent("display_only_not_signing_or_dispatch_authority");
  });

  it("renders the no-pending-recovery variant without inventing semantics", () => {
    render(
      <V13RecoveryProjectionPanel
        payload={{ ...validPayload, recovery: null }}
      />,
    );
    expect(screen.getByTestId("v13-recovery-recovery-note")).toHaveTextContent(
      "无恢复挂起",
    );
    expect(screen.getByTestId("v13-recovery-panel-authority")).toHaveTextContent(
      V13_RECOVERY_AUTHORITY_DECLARATION,
    );
  });
});
