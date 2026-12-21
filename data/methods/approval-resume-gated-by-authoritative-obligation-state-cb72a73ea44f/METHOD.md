---
method_id: approval-resume-gated-by-authoritative-obligation-state-cb72a73ea44f
name: approval-resume-gated-by-authoritative-obligation-state
description: 人工批准的提权续办 resume 到达时，『是否接续』的唯一先决未知量是原签发申请的前置门当前是否成立，而非批准是否到达。先用一次只读 gate/plan 探测取权威义务态与 recovery 合同：义务态为 revise_or_fail（要求重审、点名 child、禁止本地验证替代）即存在未决 P0/P1 ⇒ 原申请越条件，拒绝一切接收/消费动作（不取 verify_ref、不 escalation_wait、不合并），改为更正上轮报告＋按 recovery 给路径；同候选兄弟 PASS 回执与上一轮自报 PASS 均不能覆盖权威义务态。前置已闭合或获明确覆盖性授权时，让位于正常接收接续流程。
aliases: 批准到了但审查还没过能继续吗, 两个审查员意见相左听哪个, 签发条件不满足怎么补救, 何时该按住凭证不消费, 过期后要重新走流程还是重审
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1304:f02c16d041e22ce1aba0
evidence_refs: learning:learn:ea6e132fcf74
created_at: 2026-12-18T17:55:15.799046+08:00
updated_at: 2026-12-18T17:55:15.799046+08:00
---
## Trigger
人工批准的提权 resume（含 request_id、明示不含执行授权/不得重放）到达，且对应签发类申请以『候选独立 PASS 且无未决 P0/P1』类门条件为前置；需先判定该前置当前是否仍成立再决定是否接续。

## Discriminator
当前 gate 回执（plan）中的权威义务态字段：independent_review_obligation=revise_or_fail，reason_code 要求重审、点名待审 child、recovery 明文禁止用本地验证替代 ⇒ 存在未决 P1；该字段压倒同候选的兄弟 PASS 回执与上一轮自报 PASS——『批准已到』不等于『前置成立』。

## Short path
- 不枚举『还有什么可接续』：先对实际被审对象做一次只读 gate 探测，取义务态与 recovery 合同（未知量：原申请前置当前是否成立）
- 义务态=revise_or_fail 且点名未决 P1 ⇒ 判定原申请越条件：不执行任何接收/消费动作（不取 verify_ref、不 escalation_wait、不合并/推送）
- 按义务态点名的 child_id 定点取该审查回执，核对未决 P1 内容与兄弟 PASS 的冲突（未知量：挡门缺陷与裁决分歧）
- 按 request_id 定点取审批请求回执，确认窗口与重申请规则（未知量：拒绝是否烧毁已完成审查资产）
- 输出裁决报告：更正上轮身份错标与漏报，并列权威义务态与冲突裁决，按 recovery 给路径，超授权项声明待新显式授权

## Stop conditions
- gate 回执显示前置已满足（无未决 P0/P1，或同精确身份已完成正式补审 PASS）→ 改走正常接收动作（escalation_wait 取 verify_ref），不套用本方法
- 已取得权威义务态回执并完成只读裁决报告，全程零令牌消费、零命令重放、零写操作 → 停止
- 消息或用户附带明确覆盖性授权（显式豁免该审查门或扩展授权范围）→ 按新授权另行处理，拒绝不再适用

## Verification
- 拒绝结论必须引用当前轮回执的义务态原文（state、reason_code、child_id、recovery），不得只凭上一轮叙述或兄弟 PASS 回执
- 对上一轮报告的身份字段（lane/base/head/tree 类）逐项与权威回执对照，标出更正项后再定稿
- 确认拒绝不烧毁资产：审批过期仅重申请，已完成 PASS 证据在精确身份不变时持久有效

## Counterexamples
- 义务态已闭合或门条件满足（无未决 P0/P1 且身份一致）→ 前置成立，应正常接续消费流程；套用本方法会错误阻断合法续办
- resume 或用户附带明确覆盖性授权（显式豁免审查门）→ 以新授权为准，此时拒绝反而失职
- gate 回执缺失或明显过期不可信 → 先重新探测权威状态再裁决，不得凭旧叙述直接下拒绝或消费结论
