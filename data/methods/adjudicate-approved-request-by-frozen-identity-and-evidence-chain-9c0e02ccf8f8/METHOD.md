---
method_id: adjudicate-approved-request-by-frozen-identity-and-evidence-chain-9c0e02ccf8f8
name: adjudicate-approved-request-by-frozen-identity-and-evidence-chain
description: 人工批准的审批/提权单按 id 恢复续办时，请求记录的 status=approved 与空 consumed_at 不构成『义务未执行』的证据：字段可能滞后，冻结身份可能已被 rebase/合并等后续路径超越。裁决按固定顺序：先读冻结体取出被授权的精确对象身份；再查目标对象权威账本的当前身份与终态；最后在该批准本应产出的产物账本中按请求 id 反查 evidence 内嵌（消费真值）。身份被超越或查到消费证据→不消费不重放，转按身份覆盖差定位真正剩余事项；身份仍现行且无消费产物→义务仍在，按原授权执行。适用于一次性签发类授权的防重复裁决。
aliases: 批准过的提权单还要不要执行, consumed_at 为空算不算已消费, 审批单冻结身份和当前 head 对不上, 凭证账本反查审批单号, 恢复续办时防重复签发
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:7892:fd78eb8b11126a62c5fb
evidence_refs: learning:learn:608d3fec74e0
created_at: 2026-12-11T17:00:20.623191+08:00
updated_at: 2026-12-11T17:00:20.623191+08:00
---
## Trigger
带请求 id 的人工批准续办到来，且该 id 是否仍有未执行义务未知——典型形态：请求记录显示 approved 但 consumed_at 为空，或其冻结身份可能已被后续路径超越。

## Discriminator
当时即可取的两条判别事实：①请求冻结体（command/justification）内绑定的精确对象身份（lane/base/head 等哈希）；②消费产物账本的 evidence 字符串是否内嵌该请求 id。请求记录自身的 status/consumed 字段可能滞后，不是消费真值；若恢复上下文中已有同构先例（更早的 resume 单被裁决『事项早已完成、不消费』），该失败模式复发概率高。

## Short path
- 先定点读取该请求的冻结体（未知量：这次批准究竟绑定了哪个对象的什么身份）
- 到目标对象的权威账本查当前身份与终态（未知量：冻结身份是否已被后续 discharged 路径超越）
- 在该批准本应产出的产物账本中按请求 id 反查 evidence 链（未知量：批准是否已被消费）
- 身份被超越或查到内嵌 id 的 evidence → 不消费不重放；再按身份覆盖差（现有 PASS/凭证绑定的 base/head vs 目标当前 head）定位真正剩余事项
- 冻结身份仍现行且无消费产物 → 义务成立，停止裁决，按原授权执行该事项

## Stop conditions
- 已在产物账本查到 evidence 内嵌该请求 id，或冻结身份已被后续 discharged 路径超越——消费裁决完成，停止一切消费/重放动作
- 冻结身份仍与目标对象当前身份一致且无任何消费产物——裁决结束，直接执行义务

## Verification
- 『不消费』结论必须同时引用冻结体中的身份绑定与账本当前状态，或 evidence 内嵌请求 id 的具体行，不得只凭 status/consumed_at 字段
- 转向剩余事项前，用身份覆盖差核对（现有凭证/PASS 绑定的 base/head vs 目标当前 head），确认新事项确无既有凭证覆盖

## Counterexamples
- 冻结身份仍现行且产物账本无该请求 id：义务真实未执行，应当消费，不适用防重复裁决
- 恢复消息或闭环回执已显式点名『凭证 X 已签发/无需执行』：单点查账即可，无需重建冻结身份
- 消费字段与产物签发为事务性原子更新的系统：直接读字段即真值
- 批准对象是可重复执行的普通命令授权而非一次性签发：改查执行审计轨迹，不适用产物 evidence 反查
