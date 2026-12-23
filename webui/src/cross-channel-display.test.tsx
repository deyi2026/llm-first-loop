import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { channelLabel } from "./core/api";
import { toChatMessage } from "./core/chat";
import { MessageItem } from "./components/conversation/MessageItem";

afterEach(() => cleanup());

describe("cross-channel session display", () => {
  it("labels CLI/WeCom/Feishu sessions from origin when legacy channel is web", () => {
    expect(channelLabel("web", "cli")).toBe("CLI");
    expect(channelLabel("web", "wecom")).toBe("企业微信");
    expect(channelLabel("web", "web")).toBe("Web");
    expect(channelLabel("feishu:p2p:ou_x", "feishu")).toBe("飞书私聊");
    expect(channelLabel("feishu:p2p:ou_x+web", "feishu")).toBe("Web · 飞书私聊");
    expect(channelLabel("wecom:p2p:u1", "wecom")).toBe("企业微信私聊");
    expect(channelLabel("wecom:group:g1+web", "wecom")).toBe("Web · 企业微信群聊");
  });

  it("projects message provenance fields into the UI model", () => {
    const message = toChatMessage({
      role: "user",
      content: "hello",
      origin_layer: "user_instruction",
      program_origin: false,
      ingress_channel: "cli",
    });
    expect(message.programOrigin).toBe(false);
    expect(message.ingressChannel).toBe("cli");
    expect(message.originLayer).toBe("user_instruction");
  });

  it("renders program injections as collapsed non-user blocks, not user bubbles", () => {
    render(<MessageItem msg={{
      role: "user",
      content: "[程序附录·非用户输入] hello",
      originLayer: "status",
      programOrigin: true,
    }} />);
    expect(screen.getByTestId("msg-program")).toBeInTheDocument();
    expect(screen.queryByTestId("msg-user")).toBeNull();
    expect(screen.getByText(/状态通知（非用户输入）/)).toBeInTheDocument();
  });

  it("shows a source tag on human messages from another ingress channel", () => {
    render(<MessageItem msg={{
      role: "user", content: "from cli", ingressChannel: "cli", originLayer: "user_instruction",
    }} />);
    expect(screen.getByTestId("msg-user")).toBeInTheDocument();
    expect(screen.getByText("CLI")).toBeInTheDocument();
  });
});
