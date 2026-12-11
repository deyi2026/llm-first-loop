// @ts-expect-error 本 tsconfig 的 types 未含 node；本文件仅在 vitest(node) 下运行
import { existsSync, readFileSync } from "node:fs";
// @ts-expect-error 同上
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

// @ts-expect-error 同上（process 未声明）
const cwd = process.cwd();
const candidates = [
  resolve(cwd, "src/tokens/conversation.css"),
  resolve(cwd, "webui/src/tokens/conversation.css"),
];
const cssPath = candidates.find((p) => existsSync(p)) ?? candidates[0];
const css = readFileSync(cssPath, "utf8");

function blockOf(selector: string): string {
  const start = css.indexOf(selector + " {");
  if (start < 0) return "";
  const open = css.indexOf("{", start);
  const close = css.indexOf("}", open);
  return css.slice(open + 1, close).replace(/\s+/g, " ").trim();
}

function declares(body: string, decl: string): boolean {
  return (" " + body).includes(" " + decl + ";");
}

describe("ChatQueue handoff 卡片布局契约（v12-d2-05 P0）", () => {
  const item = blockOf(".v2-chat-queue-item.handoff");
  const children = blockOf(".v2-chat-queue-item.handoff > *");
  const actions = blockOf(".v2-chat-queue-item.handoff .v2-chat-queue-actions");

  it("handoff 卡片纵向排布且不被内容撑宽", () => {
    expect(item).not.toBe("");
    expect(declares(item, "flex-direction: column")).toBe(true);
    expect(declares(item, "min-width: 0")).toBe(true);
  });

  it("事实子元素可收缩并对长串换行（不隐藏事实）", () => {
    expect(children).not.toBe("");
    expect(declares(children, "min-width: 0")).toBe(true);
    expect(declares(children, "overflow-wrap: anywhere")).toBe(true);
    expect(declares(children, "display: none")).toBe(false);
  });

  it("actions 可换行且不再固定宽度", () => {
    expect(actions).not.toBe("");
    expect(declares(actions, "flex-wrap: wrap")).toBe(true);
    expect(declares(actions, "flex: none")).toBe(false);
  });

  it("普通队列项布局未被改动（仍为 row）", () => {
    const base = blockOf(".v2-chat-queue-item");
    expect(declares(base, "display: flex")).toBe(true);
    expect(declares(base, "flex-direction: column")).toBe(false);
  });
});
