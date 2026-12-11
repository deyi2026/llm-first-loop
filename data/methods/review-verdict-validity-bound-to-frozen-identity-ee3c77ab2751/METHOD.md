---
method_id: review-verdict-validity-bound-to-frozen-identity-ee3c77ab2751
name: review-verdict-validity-bound-to-frozen-identity
description: 续跑/恢复任务需要审查裁决时，先对具名的前序独审 child 做一次结构化终态查询：terminal+collected 且带可解析 verdict ⇒ 复用有效证据，不重复同一审查调用。verdict 的有效期边界是它的精确冻结身份（lane/base/head 字符串绑定），不是审批回执过期或账本陈旧：身份未变 ⇒ 旧 PASS 仍权威，审批过期只需补领回执；补丁改变制品（新 head）后 ⇒ 旧裁决对新身份作废，恰好派发一次绑定新 base/head 的新独立审查，绝不把旧 PASS 冒充为覆盖新 head。terminal 但无 verdict（failed/truncated 等）= 无结论，走契约重派路径，不得误判为需返工。
aliases: 旧审查结果还算数吗, 改了 head 还要重审吗, 前一个 child 的结论能沿用吗, 审批过期还要重新审吗, 审查结论跨 commit 沿用
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:5070:cb27b266ac31bf5b804a
evidence_refs: learning:learn:b298d79995d7
created_at: 2026-12-06T08:54:46.235534+08:00
updated_at: 2026-12-06T08:54:46.235534+08:00
---
## Trigger
任务书声称前序委派审查 child 为 in_flight/窗口已过期/上次运行失败，或补丁已改变被审制品，而下一步需要有效审查 verdict 才能继续门禁/合并。

## Discriminator
具名 child 的结构化终态字段（terminal/outcome/settlement_state）与 verdict 载荷内的 lane/base/head 绑定，这两类都是当时可观察事实，足以同时驳倒简报里的陈旧状态声称、并与当前制品冻结身份做字符串比对。

## Short path
- 对任务点名的 child 做一次结构化终态查询，未知量：是否存在真实结论？
- terminal+collected ⇒ 读一次 verdict 载荷，未知量：其身份绑定是否匹配待裁决制品？
- 匹配 ⇒ 复用并跳过重复独审；若仅审批回执过期，只做 verify receipt 补领。
- 修改制品得到新 head 后 ⇒ 宣布旧裁决对新身份作废，恰好派发一次绑定新 base/head 的独立审查。
- terminal 但无可解析 verdict ⇒ 按无结论处理并走契约重派；不解析 final_answer 文本充当结论。

## Stop conditions
- 拿到身份绑定（lane/base/head）与当前冻结身份逐字相等的 verdict。
- 结构化终态证明该 child 无结论，且重派责任已交给契约恢复路径。

## Verification
- 每次复用主张前做字符串比对：verdict 载荷 base/head == 当前制品冻结 base/head。
- 新派审查的绑定 head == 补丁后新冻结 head；旧 PASS 只作历史证据引用。
- 绝不把绑定旧 head 的 PASS 陈述为覆盖新 head。

## Counterexamples
- child 仍在运行（local_active=true）：复用与重派都不做，按契约继续有界轮询。
- verdict 绑定的 base/head 与待裁决制品不同：对本任务作废，不可复用。
- 已存在真实 REVISE 或身份矛盾记录：这是真结论，必须永久阻断，绝不能因执行失败语义被转成可重派。
- 门禁契约明确禁止跨会话/跨审查者复用 verdict：遵循契约，本方法默认不适用。
