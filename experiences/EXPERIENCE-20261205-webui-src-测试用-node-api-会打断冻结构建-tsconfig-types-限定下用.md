---
title: webui/src 测试用 node API 会打断冻结构建：tsconfig types 限定下用 @ts-expect-error，且 ?raw 导入在本项目返回空串
scenario: "在 webui/src 下新增 vitest 测试并需要读取磁盘文件（如校验 CSS 契约）时：直接 import node:fs/node:path 或使用 process 会让 `npm run build`（node scripts/build-with-source-binding.mjs → tsc -b + vite build）在 tsc 阶段失败，且脚本会先删除 dist/.lfl-webui-source.json，导致冻结候选无法产出合规 dist、隔离装配必被拒。"
root_cause: "webui/tsconfig.json 的 types 字段只含 [\"vitest/globals\",\"@testing-library/jest-dom\"]，且 package.json/node_modules 均无 @types/node；webui/src 下唯一使用 node API 的文件触发 TS2307/TS2591，而 build-with-source-binding.mjs 在 tsc 前先删除 dist/.lfl-webui-source.json，失败即无合规产物"
solution: "不要新增依赖、不要改 tsconfig：保留 node:fs 读取逻辑，在 import 行与 process 使用行前各加一行 `// @ts-expect-error`（注明「本 tsconfig 的 types 未含 node；本文件仅在 vitest(node) 下运行」）。验证口径：先 `./node_modules/.bin/tsc -b`（与构建同口径）必须 exit 0，再只跑受影响单文件 vitest（需可写 TMPDIR，沙盒禁 /var/folders）。不要改用 `?raw` 静态导入——本项目实测返回空字符串，会让 tsc 通过但断言全部失败。"
evidence: "组合构建 tsc -b 4 错误（TS2307 node:fs/node:path、TS2591 process）；修复后 tsc -b exit 0、vitest run src/v12-d2-05-handoff-layout.test.ts → 4 passed；?raw 方案实测 TYPE string LEN 0（debug 测试，跑后即删）；lane 与组合 tsconfig/package.json/conversation.css sha 一致"
tags: [webui, vitest, tsc, node-types, build-with-source-binding, frozen-candidate]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T11:32:19.184746+08:00"
updated_at: "2026-12-05T11:32:19.184746+08:00"
---