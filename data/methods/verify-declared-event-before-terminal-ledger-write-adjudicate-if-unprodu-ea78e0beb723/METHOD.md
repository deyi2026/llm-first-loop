---
method_id: verify-declared-event-before-terminal-ledger-write-adjudicate-if-unprodu-ea78e0beb723
name: verify-declared-event-before-terminal-ledger-write-adjudicate-if-unproduced
description: 受管队列/状态机的终态登记动作（如 done）的必填参数，按工具自身 schema 只能登记『真实已发生的外部事件』的产物（如真实 merge SHA），而当前指令只下达登记、未安排产生该事件的步骤甚至明确禁止引发它时，先用两条当时可读的机械事实裁决：schema 对参数出处与工具边界的原始声明，加上对权威状态的一次只读探针。若事件未发生，该指令在不造假值或越界的前提下不可满足：立即停止、拒绝虚构或占位值、冻结已取得的槽位与状态，交回结构化裁决请求（授权执行一次精确事件 / 授权方自办并回供真实值 / 指出隐藏自动通道），裁决后只执行所选选项一次。
aliases: 拒绝写假账本, 确认合并真的发生过再收尾, 两条指令打架时停下来问而不是编值, 工具说只登记不执行时下一步怎么办, 不给占位值
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:2272:c6791dc81d854f5035ae
evidence_refs: learning:learn:34cb3815ff45
created_at: 2026-12-04T13:22:55.856302+08:00
updated_at: 2026-12-04T13:22:55.856302+08:00
---
## Trigger
用户精准指令要求执行状态机/队列的终态登记动作（如按实际版本 done），其必填参数按工具 schema 语义必须登记真实已发生的外部事件产物，而同一指令未安排或明确禁止产生该事件的步骤

## Discriminator
两条行动前已暴露的事实：(1) 该工具完整 schema 自述『本工具不执行 git 操作』、参数由调用方登记真实值——终态动作不产生事件只登记事件；(2) 持槽期间一次只读探针显示权威状态未变（main HEAD 仍为原 SHA）——事件确实未发生。两条事实与指令边界合取 → 终态动作在不伪造或越界的前提下不可满足

## Short path
- 严格按纠正后的精确参数执行指令点名的下一步调用，不刷新基线、不循环重试
- 终态写之前读一次该工具完整 schema，钉死终态参数的取值出处与工具边界声明
- 若 schema 声明仅登记不执行，做一次只读权威探针检验事件是否已发生（如 rev-parse main）
- 事件未发生且被禁止引发 → 宣告矛盾、逐字引用 schema 原文为证、拒绝虚构值，给出枚举式裁决请求并冻结槽位零写
- 仅执行被裁决选项一次，登记真实值后立即停止

## Stop conditions
- schema 声明工具自身执行该事件（参数可选或为输出）→ 直接按 expected_version 完成终态动作，不裁决
- 只读探针显示事件已发生（main 已推进为真实 merge commit）→ 用实测真实值完成登记
- 参数在 schema 中可空且空值合法 → 不为非必需值阻塞
- 授权方已裁决 → 执行所选选项一次并停止

## Verification
- 裁决请求逐字引用 schema 对参数出处/工具边界的原始声明作为证据
- 附上探针回执（权威状态 SHA 未变）与槽位持有事实
- 确认裁决前零 git 写操作、槽位与队列版本未被移动

## Counterexamples
- schema 声明工具自身完成事件（done 内部执行合并、参数可选/输出）→ 直接执行，不需要停下来问
- 探针显示事件已发生（main 已到新 merge commit）→ 直接按实测 SHA 登记，不裁决
- 矛盾只是措辞含糊但存在字面可满足读法（如契约明示允许空 merge_commit）→ 优先字面可满足读法继续，不为可解释的歧义叫停
- 低风险草稿态存储且契约明示接受占位值 → 账本诚实性约束不适用
