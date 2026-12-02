import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Web V2（对齐 DeepSeek Harness Web）：Vite + React + TS。
// base="/ui/v2/"：构建产物由 FastAPI 挂载于 /ui/v2（与原版 / 并存，互不干扰）。
export default defineConfig({
  base: "/ui/v2/",
  // CI worktrees may symlink node_modules from the main checkout. That target
  // is read-only under the Host sandbox; route Vitest/Vite cache to the
  // candidate's own ignored data dir when the CI launcher sets this variable.
  cacheDir: process.env.LFL_CI_VITE_CACHE_DIR || undefined,
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      // 开发期直连后端（与生产同源 API，跨端同步/流式端点全复用）
      "/api": "http://localhost:8902",
      "/health": "http://localhost:8902",
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    // P1 采集接线：captureWorklet 经 `new URL(..., import.meta.url)` 引用且 <4KB，
    // 默认会被内联成 data: URL——AudioWorklet.addModule 需要可寻址的同源模块 URL
    // （data: URL 的 worklet 模块跨浏览器不保证可用），强制始终产出独立 asset 文件。
    assetsInlineLimit(filePath) {
      if (filePath.endsWith("captureWorklet.js")) {
        return false;
      }
      return undefined;
    },
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
    // git 跟踪的 WebUI 测试全部位于 src/；显式 include + exclude 防止 Vitest
    // 默认扫描把 webui/.tmp-tmp（Python pytest tmp_path/符号链接 fixture 残留，
    // 如 lfl-prebackup-evil -> /etc）等临时目录卷入收集导致 EACCES/误收集。
    include: ["src/**/*.{test,spec}.{js,ts,jsx,tsx}"],
    exclude: ["**/node_modules/**", "**/.tmp-tmp/**", "**/dist/**"],
  },
});
