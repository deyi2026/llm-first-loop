---
title: 「无写面」结论须按字段语义效果枚举写路由，不能按功能名归类（max_tokens 漏计）
scenario: V12-D2-04 判定 UI-13「预算调整/保存/恢复默认」无可安全复用权威：枚举 web 54 条写路由，命中 budget|iteration|timeout|param|setting|config|strategy 的仅 /api/v1/video/config，据此结论「无预算写端点」并保持无控件；B8 用 grep adjust|save|restore_default 独立复核得到同样结论。统筹纠偏：provider/model 输出预算（max_tokens）已有受管写面，UI-13 不能笼统称无写面。
root_cause: 按路由名/功能名归类写面（“供应商配置”“video config”），未按字段的语义效果归类；检索词偏窄（budget|iteration|timeout|param|setting|config|strategy 与 adjust|save|restore_default 都不含 max_tokens/token/limit）。
solution: 1) 结论「无 X 写面」前，先把 X 的语义效果拆成具体字段（预算 = max_tokens / max_input_tokens / max_iterations / timeout_s / history_budget_chars 等），再在每条写路由的请求 schema 与前端表单里逐字段检索，不只搜功能名或动作名。2) 写路由按「它能改哪些限额类字段」列表，而非按路由名归类。3) 检索词同时覆盖字段名与动作名（max_tokens、token、limit、budget、adjust、save、restore_default）。4) 结论按作用域分别表述（输出 token 预算 vs 轮次预算），避免一个过宽结论覆盖另一个。5) 复核方与原判定方用了同一组窄关键词时会互相“确认”错误结论——交叉复核必须换检索维度（字段名维度）。
evidence: "本轮只读复核（lane worktree .worktrees/v12-d2-01-ui-closure-20261204）：webui/src/components/layout/ProviderManager.tsx:168-177,1007-1011,596,657,1083,87-91；src/llm_loop/web/provider_routes.py:121,284；provider_admin.py:570-580,522-531,166-206,544-566；schemas.py:323,428,520；llm/providers.py:430-434；llm/client.py:2141。统筹纠偏见 V12-D2-05 指令；更正已发 interop 30e93d2776b8 / 16ec7ecf8469；D2-04 文档 §6/§7 旧口径已由 20261205-v12-d2-05-ui-acceptance-addendum.md §2 更正。"
tags: [写面枚举, 口径过宽, UI-13, max_tokens, 交叉复核]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T00:33:49.119181+08:00"
updated_at: "2026-12-05T00:33:49.119181+08:00"
---