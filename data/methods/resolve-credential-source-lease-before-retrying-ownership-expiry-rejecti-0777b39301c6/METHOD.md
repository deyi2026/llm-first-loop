---
method_id: resolve-credential-source-lease-before-retrying-ownership-expiry-rejecti-0777b39301c6
name: resolve-credential-source-lease-before-retrying-ownership-expiry-rejection
description: 跨会话复用的资格凭证在受理门禁被确定性拒绝、reason 点名宿主所有权或租约时效（如 review_not_host_owned_or_expired）时，拒绝码本身就是判别面：它点名的谓词不在被拒调用的参数空间里，改未点名参数（lane 版本、scope 拼写）重发不可能改变结果，只能通过对来源具名 child 的一次 topology/lease 定点读裁决。租约过期或所有权属先前会话 → 即使凭证本体 qualification=PASS、SHA 一致也不可受理：本体有效≠通道可受理。此时唯一未知量已裁决完毕，冻结凭证身份，报『本体有效、通道关闭』，交权威侧重签发或授权本会话重审两条最小正规路径；与『命名缺失字段即差分』卡互补——那条管可填补字段，这条管不可现场修复的时效/所有权谓词。
aliases: 独审凭证跨会话不被受理, 子代理租约过期后凭证还能用吗, 合并审批接线被拒先查什么, 凭证本体PASS但签发通道拒收, 昨日会话的审查今天来接线, 门禁拒绝别急着换参数重发
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:751:51b1bd6fbe58637d89a2
evidence_refs: learning:learn:b17199f6c9c1
created_at: 2026-12-03T01:44:59.582811+08:00
updated_at: 2026-12-03T01:44:59.582811+08:00
---
## Trigger
接手跨会话交接的合并/发布接线：需复用先前会话中具名子代理产出的资格凭证，凭证受理类门禁调用（verify_receipt / 审查回执核验）返回确定性拒绝，reason 形如 review_not_host_owned_or_expired（点名宿主所有权或时效），而非参数缺失类错误码。

## Discriminator
拒绝码自己点名了仅有的两个待决谓词：凭证是否仍归当前 Host 所有、来源会话租约是否已过期——两者都不在被拒调用的参数里，调 lane 版本等未点名变量不可能改变结果；它们由对来源 child 的一次 topology/lease 定点读直接裁决（本集读得 terminal/settled 且 lease expired=true）。凭证本体有效性（qualification=PASS、候选 SHA 逐字一致）是另一个独立可读事实，必须与通道可受理性分开判定。

## Short path
- 照常完成记账与 plan 级读（lane_update、merge_review_start(plan)），确认现行规则要求哪些门；不重复 full_test/R9。
- 遭遇『not_host_owned_or_expired』类拒绝后，先列出 reason 点名的谓词，并核对拟改参数（lane 版本等）不在其中——据此禁止无差别重发。
- 对凭证来源的具名 child 做一次 topology/lease 定点读，裁决所有权/时效谓词。
- 做一次资格域 status/admission 读，裁决本体有效性（qualification、SHA 绑定）。
- 谓词判死（过期/他属）→ 不再重发受理调用；冻结 child_id+候选 SHA，投递 blocked 交接，给出 A：权威侧对现存 PASS 签发可受理凭证 / B：授权本会话内一次重审，然后停止。

## Stop conditions
- 来源 child 定点读得租约 expired=true 或所有权属先前会话 → 立即停止一切受理/门禁重发，转 blocked 交接。
- 所需处置（权威侧重签发或本会话重审授权）均在本会话权限之外 → 报告二选一并停止，不代行批准、不自行重跑。
- 定点读显示租约存活且所有权属当前会话 → 本方法终止，转按 reason 其余命名维度做单次修复重试。

## Verification
- 报告中『本体有效』与『通道拒收』分别引用两类独立回执：admission/status（qualification、SHA）与 topology/lease（terminal、expired），不互相替代。
- 首次点名谓词类拒绝后，不存在对同一受理调用的未裁决重发；任何重发都对应 reason 点名且已被定点读裁决的谓词。
- blocked 交接冻结凭证身份（child_id、候选 SHA），且只列出本会话权限边界内的最小正规解锁路径。

## Counterexamples
- reason 点名的是可填补字段或授权内可修复前置（缺命名参数、index 未清理、版本陈旧、scope 拼写）→ 走『机械译差分-单次修复重发』分支，不升级为 blocked 交接。
- 定点读显示来源 child 租约存活且所有权属当前会话 → 所有权/时效谓词为真，孤立拒绝应转查其他命名维度（已消费令牌、kind 绑定），『停止重发』结论不成立。
- 凭证来源没有可读状态面（无 topology/status 类工具）→ 无法裁决谓词，退化为单次探针+blocked 交接，跳过本体/通道分解，不凭推测断言过期。
