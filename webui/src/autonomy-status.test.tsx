import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AutonomyStatus } from "./components/conversation/AutonomyStatus";
import { api, fetchRead } from "./core/api";

vi.mock("./core/api", () => ({ api: vi.fn(), fetchRead: vi.fn() }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.resetAllMocks(); });
const row = { state: "waiting", reason: "approval", mandate_id: "m1", revision: 2, goal_id: "g1",
  runs_used: 1, max_runs: 4, expires_at: 1800000000, recheck_at: 0, controllable: true };
const reply = (state: string, revision: number) => ({ status: 200, data: { autonomy: {
  ...row, state, revision, reason: state === "paused" ? "user_pause" : "approval",
} } });

it("shows actual wait, sends scoped CAS and refreshes after pause and resume", async () => {
  vi.mocked(fetchRead).mockResolvedValueOnce(reply("waiting", 2)).mockResolvedValueOnce(reply("paused", 3))
    .mockResolvedValueOnce(reply("waiting", 4));
  vi.mocked(api).mockResolvedValue({ status: 200, data: { ok: true } });
  render(<AutonomyStatus sessionId="s1" running={false} />);
  expect(await screen.findByText(/等待审批/)).toBeTruthy();
  fireEvent.click(screen.getByText("暂停接续"));
  fireEvent.click(await screen.findByText("恢复接续"));
  expect(await screen.findByText("暂停接续")).toBeTruthy();
  expect(vi.mocked(api).mock.calls.map(call => JSON.parse(String(call[1]?.body)))).toEqual([
    { session_id: "s1", mandate_id: "m1", revision: 2, action: "pause" },
    { session_id: "s1", mandate_id: "m1", revision: 3, action: "resume" },
  ]);
});

it("cancel does not revoke, conflict refreshes without replay", async () => {
  vi.mocked(fetchRead).mockResolvedValueOnce(reply("waiting", 2)).mockResolvedValueOnce({
    status: 200, data: { autonomy: { ...row, state: "completed", reason: "", controllable: false } },
  });
  vi.mocked(api).mockResolvedValue({ status: 409, data: {} });
  vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  render(<AutonomyStatus sessionId="s1" running={false} />);
  fireEvent.click(await screen.findByText("撤销授权"));
  expect(api).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("撤销授权"));
  expect(await screen.findByText(/目标已完成/)).toBeTruthy();
  expect(screen.queryByText("恢复接续")).toBeNull();
  expect(api).toHaveBeenCalledTimes(1);
});

it("does not substitute stopped for an unreadable ledger", async () => {
  vi.mocked(fetchRead).mockResolvedValue({ status: 503, data: {} });
  render(<AutonomyStatus sessionId="s1" running={false} />);
  expect(await screen.findByText(/状态暂不可用/)).toBeTruthy();
  expect(api).not.toHaveBeenCalled();
});

it("shows continuation notice and CI wait text from projection", async () => {
  vi.mocked(fetchRead).mockResolvedValue({
    status: 200,
    data: { autonomy: { ...row, state: "active", reason: "", goal_generation: "g1",
      notice_code: "completion_conflict",
      notice: "目标仍在进行，完成状态写入冲突。尚未确认下一次接续。" } },
  });
  render(<AutonomyStatus sessionId="s1" running={false} />);
  expect(await screen.findByText("目标仍在进行，完成状态写入冲突。尚未确认下一次接续。")).toBeTruthy();
  cleanup();
  vi.mocked(fetchRead).mockResolvedValue({
    status: 200,
    data: { autonomy: { ...row, state: "waiting", reason: "ci", notice_code: "ci_wait", notice: "" } },
  });
  render(<AutonomyStatus sessionId="s1" running={false} />);
  expect(await screen.findByText("已提交检查，正在等待 CI 回执。")).toBeTruthy();
});

it("shows pending delivery authorization and posts approve once", async () => {
  vi.mocked(fetchRead).mockResolvedValue({
    status: 200,
    data: {
      autonomy: {
        ...row,
        state: "active",
        reason: "",
        delivery_authorizations: [
          { envelope_id: "AUTH-1", status: "requested", capabilities: { terminal: {} } },
        ],
      },
    },
  });
  vi.mocked(api).mockResolvedValue({ status: 200, data: { ok: true } });
  vi.spyOn(window, "confirm").mockReturnValueOnce(true);
  render(<AutonomyStatus sessionId="s1" running={false} />);
  expect(await screen.findByText(/授权包 待批准/)).toBeTruthy();
  fireEvent.click(screen.getByText("批准一次授权"));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
  expect(JSON.parse(String(vi.mocked(api).mock.calls[0][1]?.body))).toEqual({
    session_id: "s1",
    request_id: "AUTH-1",
    action: "approve",
  });
});
