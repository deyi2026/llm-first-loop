// V12-D2-30②：长 handoff/接续内容下，用户普通滚动必须能到达操作按钮。
// 真实因果（源码 + D2-29 实机）：.v2-chat-queue → main.v2-conversation → .v2-main → .v2-shell{overflow:hidden}
// 之间没有任何 overflow:auto/scroll；dock 自身 flex:0 1 auto 且 min-height:auto 不能收缩到内容以下，
// 长内容溢出后被 shell 裁剪 → 只有 scrollIntoView 能程序化滚动 shell 才可见，普通滚动到不了。
// 契约：dock 高度有界 + 内部纵向可滚动；窄屏块不得解除该有界滚动；不回归 D2-05 handoff 布局契约。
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

function blockOf(selector: string, source: string = css): string {
  const start = source.indexOf(selector + " {");
  if (start < 0) return "";
  const open = source.indexOf("{", start);
  const close = source.indexOf("}", open);
  return source.slice(open + 1, close).replace(/\s+/g, " ").trim();
}

function declares(body: string, decl: string): boolean {
  return (" " + body).includes(" " + decl + ";");
}

function mediaBlock(query: string): string {
  const at = css.indexOf(`@media (${query})`);
  if (at < 0) return "";
  const open = css.indexOf("{", at);
  let depth = 1;
  let i = open + 1;
  while (i < css.length && depth > 0) {
    if (css[i] === "{") depth += 1;
    else if (css[i] === "}") depth -= 1;
    i += 1;
  }
  return css.slice(open + 1, i - 1);
}

describe("V12-D2-30②：长 handoff 内容下操作按钮可由用户普通滚动到达", () => {
  const dock = blockOf(".v2-chat-queue");

  it("dock 高度有界且内部纵向可滚动（不再被 .v2-shell{overflow:hidden} 裁剪）", () => {
    expect(dock).not.toBe("");
    expect(/max-height:\s*[^;]+;/.test(dock)).toBe(true);
    expect(declares(dock, "overflow-y: auto")).toBe(true);
  });

  it("窄屏块不解除有界滚动", () => {
    const media = mediaBlock("max-width: 640px");
    expect(media).not.toBe("");
    const dockMobile = blockOf(".v2-chat-queue", media);
    expect(declares(dockMobile, "max-height: none")).toBe(false);
    expect(declares(dockMobile, "overflow: visible")).toBe(false);
    expect(declares(dockMobile, "overflow-y: visible")).toBe(false);
  });

  it("不回归 D2-05 handoff 布局契约（列向 / actions 可换行 / 普通项仍 row）", () => {
    const item = blockOf(".v2-chat-queue-item.handoff");
    const actions = blockOf(".v2-chat-queue-item.handoff .v2-chat-queue-actions");
    const base = blockOf(".v2-chat-queue-item");
    expect(declares(item, "flex-direction: column")).toBe(true);
    expect(declares(actions, "flex-wrap: wrap")).toBe(true);
    expect(declares(base, "flex-direction: column")).toBe(false);
  });
});
