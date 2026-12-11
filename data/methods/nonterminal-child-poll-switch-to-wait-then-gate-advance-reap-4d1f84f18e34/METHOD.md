---
method_id: nonterminal-child-poll-switch-to-wait-then-gate-advance-reap-4d1f84f18e34
name: nonterminal-child-poll-switch-to-wait-then-gate-advance-reap
description: 受限租约下驱动受管多单元流水线（分批审查等）时，非终态子单元回执（child_state=running，『尚未结算；可继续父级工作…或稍后再次查询』）是行动切换信号，不是重发同一查询的许可。推进调用（merge_review_start 类）的回执自带 resumed_pass/resumed_running/spawned 字段——单元终态回收与新单元启动由它一次完成，逐 child 轮询对推进是冗余的；租约点名的受管等待原语负责阻塞到状态变化。故每个在途 child 至多轮询一次确认状态，随后交替『等待原语→推进调用』，仅对推进回执点名的新终态单元各取一次 verdict；repeat_guard 标记同一精确调用重复时，立即换动作或转入结算，不再原样重发。
aliases: 子任务还在running就别再发同样的查询, 用推进调用收割已完成的批次, repeat_guard响了该换什么动作, 等子审查跑完别空转轮询, 非终态回执说稍后再查就先干别的, 受管流水线催单催出一堆重复调用
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:5010:9c8190c2794a46dadf88
evidence_refs: learning:learn:2210b8305010
created_at: 2026-12-06T18:49:22.442622+08:00
updated_at: 2026-12-06T18:49:22.442622+08:00
---
## Trigger
工具受限租约下的受管多单元流水线：异步子单元回执为非终态（running/『尚未结算』），且租约已点名受管等待原语与能推进全局的 gate/推进调用。

## Discriminator
当时已可见的三事实：①非终态回执明示『可继续父级工作/稍后再次查询』，并未要求立即重查同一 child；②推进调用回执含 resumed_pass/spawned 字段，证明终态回收与新单元启动由推进调用一次完成，逐 child 轮询对推进冗余；③repeat_guard 已标记同一精确调用重复执行并要求停止重复探索。三者把『下一步』从『继续查所有 child』缩成『等待→推进→只取新终态 verdict』。

## Short path
- 每个在途 child 各发一次 subagent_result 确认状态；读到非终态即停，不重发同一查询
- 读非终态回执提示语义：优先做父级可推进工作，否则进入受管等待
- 发租约点名的受管等待原语，阻塞到任一子单元状态变化
- 发一次推进调用；其回执的 resumed_pass/resumed_running/spawned 即权威单元状态清单（spawned 为空=时机过早，回退等待）
- 只对回执标为新终态的单元各发一次 subagent_result 取 verdict
- 循环『等待→推进』直到推进被义务拒绝（回执自带 reason/recovery）或全部单元终态，再结算报告

## Stop conditions
- 推进回执显示全部单元已回收，或推进被义务/合同拒绝（如 revise_or_fail 类 reason）
- 每个新终态单元均已取得一份 verdict
- 同一精确调用第二次被 repeat_guard 标记——必须换动作或转入结算

## Verification
- 重复调用审计：每个非终态 child 的 identical 调用应 ≤1 次（本集对照：同一 child 被原样重查约 8 次，duplicate_calls=28）
- 已取 verdict 的单元集合与推进回执 resumed_pass 集合一一对应，无漏取、无多取
- 义务/阻断状态以推进或 plan 回执原文为准，不凭轮询印象推断

## Counterexamples
- 回执已是终态但正文缺 verdict——此时 subagent_result 正是取 verdict 的正确且非重复动作
- 租约未点名等待原语、也不存在可推进全局的 gate 调用，只能逐 child 轮询——改为带次数上限的有界轮询，而非套用本卡
- 任务书以『等待参数＋次数上限』明确定义了轮询预算合同——按该预算对每次调用计数执行，本卡的『单次确认后改等待』不覆盖预算计费语义
