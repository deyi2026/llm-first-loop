---
title: "R9 棘轮\"被改动文件零诊断\"下的 Pyright 清零：基线对照、级联效应与禁用手段的替代姿势"
scenario: "在 LFL 仓库按 R9 静态诊断棘轮（ruff + pyright 全树）清零某条 lane 的 Pyright error：该 lane 有 38 个改动 .py、350 个 error（src 42 + tests 308），且禁止 type: ignore / cast / 降低门禁。"
root_cause: "R9 静态诊断棘轮（scripts/check_static_diagnostics.py）对\"被改动文件\"要求零诊断，且新增诊断与历史债同样 DENY；D 批在 src 动态附加属性/巨型函数内联块/测试桩上缺少与运行期一致的类型面。"
solution: "1) 复现必须与 R9 同配方：cwd=该工作树 + PYTHONPATH=$PWD/src + 同一 venv 的 `python -m pyright --outputjson`；否则 import 会解析到 root src，产生假诊断。2) 先建基线对照：`git archive main | tar -x -C /tmp/...` 后对同一批已存在文件跑同一命令，区分\"本 lane 引入\"与\"被触碰的历史债\"（棘轮两者都拦）。3) 根因优先：D 批字段实际写在 per-session 桶 `_RunState` 上却声明在未实例化的 `RunState` 上 → 在真实容器补声明；生产在异常上动态附加属性 → 给异常类补\"仅类型声明（无类级默认值）\"，运行期 hasattr/getattr 行为逐字不变。4) 注意级联：给生产类补 Optional 声明后，读取该属性的测试会新增 OptionalSubscript/MemberAccess 诊断，必须同步做真实收窄（assert isinstance/… is not None 属加强型断言）。5) `setattr(obj, \"常量名\", v)` 会被 ruff B010 拦；禁止 cast/ignore 时改用桩子类显式声明或生产类类型声明。6) 巨型函数 \"Code is too complex to analyze\" 把内联块原样外提后，可能暴露第二个真实诊断（循环内嵌套 def 的自引用类型推断）→ 改模块级工厂并保持定义时绑定等价。7) 分文件并行委派时用 write_scope 限定单文件单 writer，并要求子代理报 before/after 实测数。"
evidence: R9 同配方实测：D 批 38 个改动 .py 由 350 error → 0 error；ruff check 同 38 文件 All checks passed；定向回归 24 文件 384 passed / 2 skipped（与修复前 D9 基线逐字一致）；main 对照（git archive main）确认 316 个为 D 引入、34 个为被触碰历史债。回执：.worktrees/longrun-l01-l02-20261204/docs/governance/submissions/20261205-longrun-d10-pyright-remediation-receipt.md
tags: [pyright, ruff, R9, static-diagnostics, type-surface, lane]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T13:11:55.675957+08:00"
updated_at: "2026-12-05T13:11:55.675957+08:00"
---