import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ChatQueue } from "./components/conversation/ChatQueue";
import { Composer } from "./components/conversation/Composer";
import { conversationStore } from "./core/conversation";
import { sessionStore } from "./core/stores";
import type { QueueItem } from "./core/types";

const REF = "attachment://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

function item(status: QueueItem["status"] = "queued"): QueueItem {
  return {
    queue_id: "q1",
    session_id: "s1",
    message: "排队正文",
    attachments: [{ ref: REF }],
    attachment_facts: [{ ref: REF, filename: "queued.txt", content_type: "text/plain" }],
    model: "glm/glm-5.3",
    reasoning_effort: null,
    reasoning_mode: "auto",
    status,
    created_at: 1,
  };
}

function installFetch(
  action: (url: string, init?: RequestInit) => Response | undefined
) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const response = action(url, init);
    if (response) return response;
    if (url.includes("/api/v1/models")) {
      return new Response(JSON.stringify({ models: [], current: null, catalog: [] }), { status: 200 });
    }
    if (url.includes("/api/v1/chat/queue?")) {
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    }
    return new Response(JSON.stringify({}), { status: 200 });
  }));
}

beforeEach(() => {
  localStorage.clear();
  sessionStore.setCurrentSession("s1");
  conversationStore.setState({
    messages: [],
    composerPrefill: null,
    streaming: true,
    backgroundRunning: true,
    activeRunGeneration: "gen-click-1",
    streamingIndex: -1,
    queueItems: [item()],
    lastError: null,
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("queue withdraw and true interject product contract", () => {
  it("队列默认展开并提供编辑/删除/立即插入三个行操作", () => {
    installFetch(() => undefined);
    render(<ChatQueue />);
    expect(screen.getByTestId("chat-queue-list")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "编辑" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "删除" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "立即插入" })).toBeInTheDocument();
    expect(screen.getByText(/当前任务结束后按序发送/)).toBeInTheDocument();
    // 附件事实以文件 chip 呈现（对齐 DSH queue.file）
    expect(screen.getByText(/queued.txt/)).toBeInTheDocument();
  });

  it("编辑成功恢复正文与附件且保留已有草稿", async () => {
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue") && init?.method === "DELETE") {
        return new Response(JSON.stringify({ ok: true, item: item() }), { status: 200 });
      }
      return undefined;
    });
    render(
      <>
        <ChatQueue />
        <Composer />
      </>
    );
    const input = screen.getByTestId("composer-input") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "已有草稿" } });
    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    await waitFor(() => expect(input.value).toBe("已有草稿\n排队正文"));
    expect(screen.getByText("queued.txt")).toBeInTheDocument();
    expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("已撤回到输入框");
  });

  it("删除只移除排队项，不回填草稿", async () => {
    let deleted = 0;
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue") && init?.method === "DELETE") {
        deleted += 1;
        return new Response(JSON.stringify({ ok: true, item: item() }), { status: 200 });
      }
      return undefined;
    });
    render(
      <>
        <ChatQueue />
        <Composer />
      </>
    );
    const input = screen.getByTestId("composer-input") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "草稿不动" } });
    fireEvent.click(screen.getByRole("button", { name: "删除" }));
    await waitFor(() => expect(deleted).toBe(1));
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("已删除该排队消息")
    );
    expect(input.value).toBe("草稿不动");
  });

  it("取消冲突把后端 detail 明确显示出来", async () => {
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue") && init?.method === "DELETE") {
        return new Response(
          JSON.stringify({ error: "queue_cancel_conflict", detail: "排队项已在发送中，无法撤回" }),
          { status: 409 }
        );
      }
      return undefined;
    });
    render(<ChatQueue />);
    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    await waitFor(() =>
      expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("排队项已在发送中，无法撤回")
    );
  });

  it("立即插入调用独立 handoff API，并显示后端 pending 状态", async () => {
    let body: Record<string, unknown> | null = null;
    installFetch((url, init) => {
      if (url.endsWith("/api/v1/chat/queue/interject") && init?.method === "POST") {
        body = JSON.parse(String(init.body ?? "{}"));
        return new Response(JSON.stringify({ ok: true, queue_id: "q1", state: "interject_pending" }), {
          status: 202,
        });
      }
      if (url.includes("/api/v1/chat/queue?")) {
        return new Response(JSON.stringify({ items: [item("interject_pending")] }), { status: 200 });
      }
      return undefined;
    });
    render(<ChatQueue />);
    fireEvent.click(screen.getByRole("button", { name: "立即插入" }));
    await waitFor(() => expect(body).toEqual({
      session_id: "s1",
      queue_id: "q1",
      run_generation: "gen-click-1",
    }));
    await waitFor(() => expect(screen.getByTestId("chat-queue-status")).toHaveTextContent("待接收"));
  });

  it("尚未取得 exact run_generation 时即使 UI 正在流式也禁用立即插入", () => {
    installFetch(() => undefined);
    conversationStore.setState({ activeRunGeneration: null });
    render(<ChatQueue />);
    const button = screen.getByRole("button", { name: "立即插入" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", "任务身份同步中，暂不可立即插入");
  });
});

describe("审批接续立即插入", () => {
  it("仅待发审批可交给当前任务，连点只发一次，不发送通知正文", async () => {
    const approval = { ...item(), origin: "escalation_resume", origin_operation_id: "ESC-A" };
    conversationStore.setState({ queueItems: [
      approval, { ...approval, queue_id: "other", origin: "task_center_plan" },
      { ...approval, queue_id: "claimed", status: "claimed" },
    ] });
    const sent: unknown[] = [];
    installFetch((url, init) => {
      if (url.endsWith("/queue/interject")) {
        sent.push(JSON.parse(String(init?.body)));
        return new Response(JSON.stringify({ ok: true }), { status: 202 });
      }
      if (url.includes("/chat/queue?")) {
        return new Response(JSON.stringify({ items: [{ ...approval, status: "interject_pending" }] }));
      }
      return undefined;
    });
    render(<ChatQueue />);
    const button = screen.getByRole("button", { name: "立即插入" });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(screen.getByTestId("chat-queue-system-status")).toHaveTextContent("待接收"));
    expect(sent).toEqual([{ session_id: "s1", queue_id: "q1", run_generation: "gen-click-1" }]);
    expect(screen.queryByRole("button", { name: "立即插入" })).toBeNull();
    expect(screen.queryByText("排队正文")).toBeNull();
  });
});

it("审批接续没有运行代次时禁用，后端拒绝时显示真实原因", async () => {
  const approval = { ...item(), origin: "escalation_resume", origin_operation_id: "ESC-A" };
  conversationStore.setState({ queueItems: [approval], activeRunGeneration: null });
  installFetch((url) => {
    if (url.endsWith("/queue/interject")) {
      return new Response(JSON.stringify({ ok: false, detail: "审批所属任务已变化，未插入" }), { status: 409 });
    }
    if (url.includes("/chat/queue?")) return new Response(JSON.stringify({ items: [approval] }));
    return undefined;
  });
  render(<ChatQueue />);
  expect(screen.getByRole("button", { name: "立即插入" })).toBeDisabled();
  conversationStore.setState({ activeRunGeneration: "gen-click-2" });
  await waitFor(() => expect(screen.getByRole("button", { name: "立即插入" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "立即插入" }));
  await waitFor(() => expect(screen.getByTestId("chat-queue-feedback")).toHaveTextContent("审批所属任务已变化"));
});
