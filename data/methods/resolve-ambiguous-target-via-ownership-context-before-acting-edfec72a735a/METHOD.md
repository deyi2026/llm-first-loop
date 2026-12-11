---
method_id: resolve-ambiguous-target-via-ownership-context-before-acting-edfec72a735a
name: resolve-ambiguous-target-via-ownership-context-before-acting
description: 点击/选择类工具对按名操作返回歧义安全中止（ambiguous_target：N 个同名候选、零副作用）时，把该回执当作免费的归属诊断而不是障碍：先消歧，再动作。用任务已持有的唯一锚（目标/会话 id 等高层标识）到每个候选的归属上下文（relations.parent、祖先卡片文本、相邻文本）中做只读比对，只对含锚的候选执行一次动作；两候选都无法用锚区分时停下回报。绝不通过换寻址方式（name→ref/坐标）强行绕过中止——那会把零副作用的诊断变成落在错误目标上的副作用，还要事后恢复。对象 ref 会随页面轮询漂移，定位-判别-点击应在同一次快照内完成。
aliases: 同名按钮点错了目标, 两个一样的按钮选哪个, ambiguous_target 报错后怎么重试, 安全中止别硬点 ref, 看父卡片认领按钮, 跳转跳到别的会话怎么办
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:2971:4d3352b93ff47ae2f4a2
evidence_refs: learning:learn:ef8b4dc8c5e3
created_at: 2026-12-06T09:12:34.021359+08:00
updated_at: 2026-12-06T09:12:34.021359+08:00
---
## Trigger
点击/选择按名进行时，工具返回歧义安全中止（如 ambiguous_target、『N 个同名候选、零副作用』），且任务持有可区分候选的唯一锚（目标 id/会话 id 等），但该锚尚未映射到具体候选。

## Discriminator
中止回执本身已枚举歧义范围（同名候选数量）并保证零副作用；快照对象自带 relations.parent 与祖先卡片文本，任务唯一锚（如 GOAL id）当时已知——即每个候选的归属判据已全部在手，只差一次只读的上下文比对，无需任何冒险动作。

## Short path
- 把中止回执当免费诊断读：确认同名候选数与零副作用；当前未知量=哪个候选属于任务锚
- 对每个候选只读其归属上下文（relations.parent/祖先卡片文本），找包含唯一锚的卡片；未知量=归属
- 仅对含锚候选执行一次动作，且在同一次快照轮次内完成定位-判别-点击（ref 随轮询漂移，不跨轮复用）
- 用动作回执的落地标识（落地 URL/session/标题）核对与锚一致；不一致立即停，不进入恢复枚举
- 若两候选上下文均不含锚或互相不可区分 → 停止并回报歧义与已见证据，请求人工裁决

## Stop conditions
- 唯一候选已按锚匹配、动作已执行且回执落地标识与锚一致
- 候选上下文均不含锚或无法区分 → 回报歧义，不强行点击
- 工具再次安全中止 → 视为判据不足信号，回到只读判别，不换寻址方式绕过

## Verification
- 点击回执的 delta/落地 URL、session 或标题与任务锚一致
- 按名重放选择不再报 ambiguous（同名候选中恰有一个匹配锚）
- 确认无其他目标出现非预期可见状态变化（未误触邻近卡片）

## Counterexamples
- 任务已明确给出候选的唯一 id/稳定坐标且无同名歧义 → 直接按 id 操作，无需上下文判别
- 中止原因是自描述的缺失字段类错误码，可机械补值重发 → 走 contract-diff 补值路径，不属于本方法
- 同名候选是真孪生（祖先/相邻上下文也完全相同，如镜像 tab）→ 任意选择等价，判别无意义，直接选一执行
- 动作是零副作用的纯读取 → 歧义试错代价可忽略，可先探测后确认，不必先走完整判别流程
