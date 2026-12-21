import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { EscalationPanel, EscalationWatcher, type EscalationRequest } from "./EscalationCenter";
import { sessionStore } from "../../core/stores";
import { conversationStore } from "../../core/conversation";

function makeReq(over: Partial<EscalationRequest> = {}): EscalationRequest {
  return {
    id: "ESC-20261124-00000001", tool_name: "execute_command",
    command: "historical-command-must-not-replay", justification: "test",
    session_id: "origin-a", origin_goal_id: "GOAL-a", origin_run_generation: "run-a",
    status: "pending", created_at: "2026-11-24T00:00:00Z", decided_at: "",
    decided_by: "", decision_note: "", ...over,
  };
}

function mockRequests(req: EscalationRequest, available = true) {
  const mock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const pending = req.status === "pending" && !req._sig_unverified;
    const body = url.includes("session-locator")
      ? { available, current: true, session_id: req.session_id }
      : { requests: url.includes("status=pending") && !pending ? [] : [req], pending_count: pending ? 1 : 0 };
    return new Response(JSON.stringify(body), { status: 200 });
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

afterEach(() => {
  cleanup();
  sessionStore.setSessions([]);
  sessionStore.setCurrentSession("");
  sessionStore.setNewSessionPending(false);
  conversationStore.setState({ composerPrefill: null });
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("提权来源与恢复", () => {
  it("弹窗准确显示来源并跳转，不发审批或消息", async () => {
    const req = makeReq();
    const fetchMock = mockRequests(req);
    sessionStore.setCurrentSession("other-session");
    const onNavigate = vi.fn();
    render(<EscalationWatcher onNavigate={onNavigate} />);
    await waitFor(() => expect(screen.getByTestId("esc-origin-" + req.id)).toHaveTextContent("GOAL-a"));
    expect(screen.getByTestId("esc-origin-" + req.id)).toHaveTextContent("run-a");
    fireEvent.click(screen.getByRole("button", { name: "打开来源会话" }));
    await waitFor(() => expect(sessionStore.getState().currentSessionId).toBe("origin-a"));
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("esc-modal")).toBeNull();
    expect(conversationStore.getState().composerPrefill).toBeNull();
    expect(fetchMock.mock.calls.every(([url]) => !String(url).includes("/review"))).toBe(true);
  });

  it.each([{ status: "expired" }, { status: "pending", _sig_unverified: true }])(
    "失效历史可回原会话重新申请（%o），不重放历史命令",
    async (state) => {
      const req = makeReq({ ...state, session_id: "origin-b" });
      const fetchMock = mockRequests(req);
      sessionStore.setCurrentSession("other-session");
      render(<EscalationPanel />);
      await waitFor(() => expect(screen.getByRole("button", { name: "重新发起审批" })).toBeEnabled());
      fireEvent.click(screen.getByRole("button", { name: "重新发起审批" }));
      await waitFor(() => expect(conversationStore.getState().composerPrefill?.text).toContain(req.id));
      expect(sessionStore.getState().currentSessionId).toBe("origin-b");
      expect(conversationStore.getState().composerPrefill?.text).not.toContain(req.command);
      expect(screen.queryByRole("button", { name: "批准" })).toBeNull();
      expect(fetchMock.mock.calls.every(([url]) => !String(url).includes("/review"))).toBe(true);
    }
  );

  it.each(["denied", "consumed"])("终态 %s 不提供重发，找不到会话不猜测跳转", async (status) => {
    const req = makeReq({ session_id: "missing", status });
    mockRequests(req, false);
    sessionStore.setCurrentSession("other-session");
    render(<EscalationPanel />);
    await waitFor(() => expect(screen.getByRole("button", { name: "打开来源会话" })).toBeEnabled());
    expect(screen.queryByRole("button", { name: "重新发起审批" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "打开来源会话" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("无法定位来源会话"));
    expect(sessionStore.getState().currentSessionId).toBe("other-session");
    expect(conversationStore.getState().composerPrefill).toBeNull();
  });
});

describe("P0-2 重新发起审批：CLI 来源不再跳回不可交互会话", () => {
  const sessionMeta = (over: Record<string, unknown> = {}) => ({
    session_id: "origin-a",
    title: "来源会话",
    created_at: "2026-11-24T00:00:00Z",
    updated_at: "2026-11-24T00:00:00Z",
    message_count: 1,
    status: "active",
    last_message_preview: "",
    pinned: false,
    channel: "web",
    web_reusable: true,
    ...over,
  });

  it.each(["expired", "failed"] as const)(
    "CLI origin（web_reusable=false，%s）→ 进入可交互新会话 + 携带原申请 id 的核对指令",
    async (status) => {
      const req = makeReq({ status, session_id: "cli-origin" });
      mockRequests(req);
      sessionStore.setSessions([
        sessionMeta({ session_id: "cli-origin", channel: "cli", web_reusable: false }),
      ]);
      sessionStore.setCurrentSession("other-session");
      render(<EscalationPanel />);
      await waitFor(() => expect(screen.getByRole("button", { name: "重新发起审批" })).toBeEnabled());
      fireEvent.click(screen.getByRole("button", { name: "重新发起审批" }));
      await waitFor(() => expect(conversationStore.getState().composerPrefill?.text).toContain(req.id));
      // 不再跳进 Web 不能发送消息的 CLI 会话，而是进入可交互的新会话
      expect(sessionStore.getState().currentSessionId).toBe("");
      expect(sessionStore.getState().newSessionPending).toBe(true);
      expect(conversationStore.getState().composerPrefill?.text).not.toContain(req.command);
    }
  );

  it("Web origin（web_reusable=true）→ 保持跳回原会话并预填核对指令", async () => {
    const req = makeReq({ status: "expired", session_id: "web-origin" });
    mockRequests(req);
    sessionStore.setSessions([
      sessionMeta({ session_id: "web-origin", channel: "web", web_reusable: true }),
    ]);
    sessionStore.setCurrentSession("other-session");
    render(<EscalationPanel />);
    await waitFor(() => expect(screen.getByRole("button", { name: "重新发起审批" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "重新发起审批" }));
    await waitFor(() => expect(sessionStore.getState().currentSessionId).toBe("web-origin"));
    expect(conversationStore.getState().composerPrefill?.text).toContain(req.id);
    expect(sessionStore.getState().newSessionPending).toBe(false);
  });

  it("web_reusable 缺失（旧元信息）→ 保守保持原有跳回行为", async () => {
    const req = makeReq({ status: "expired", session_id: "legacy-origin" });
    mockRequests(req);
    const legacy = sessionMeta({ session_id: "legacy-origin" });
    delete (legacy as Record<string, unknown>).web_reusable;
    sessionStore.setSessions([legacy as never]);
    sessionStore.setCurrentSession("other-session");
    render(<EscalationPanel />);
    await waitFor(() => expect(screen.getByRole("button", { name: "重新发起审批" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "重新发起审批" }));
    await waitFor(() => expect(sessionStore.getState().currentSessionId).toBe("legacy-origin"));
    expect(sessionStore.getState().newSessionPending).toBe(false);
  });
});
