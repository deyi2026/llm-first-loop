---
method_id: revise-verdict-coverage-artifact-verify-then-authorized-counter-review-b379b1110803
name: revise-verdict-coverage-artifact-verify-then-authorized-counter-review
description: 分批独立审查中某单元返回 REVISE 且 findings 自述为『未验证/not a proven code defect』、其否定性搜索自述 bounded/partial 且 0 匹配时，按疑似覆盖性假阳性裁决：逐条对具名符号做定点定义检索、对具名文本绑定做逐字比对，产出可第三方复核的正面反证；同一冻结 head 已有的全量测试门 exit0 CLEAN 记录本身即排除『成员缺失则套件必挂』类假设分支。反证必须经唯一授权通道送裁——counter_review 通常仅 lane owner 会话可发起，统筹会话投 help 附全部证据与精确调用参数；绝不自签翻转 verdict、不改冻结候选、不拿 full_test/R9 PASS 冒充该单元审查结论；预先声明窗口过期后换新 reviewer 重建 plan 的合规兜底。核心不变量：有界搜索的 0 匹配不构成不存在证明，裁决权永远不归证据制造方。
aliases: 审查员没查到就说有问题, P1 findings 怎么反驳, 跨切片依赖漏检误报, 证据递给 lane owner 复裁, reviewer bounded search false positive
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:2248:cd14bbd91c0077b73458
evidence_refs: learning:learn:dc0f816fc31c
created_at: 2026-12-10T01:46:30.263627+08:00
updated_at: 2026-12-10T01:46:30.263627+08:00
---
## Trigger
分批独立审查计划中某单元返回 REVISE（p0=0、P1 级 findings），finding 文本自述为跨切片依赖『未能验证/not a proven code defect』，其否定性搜索自述 pattern-restricted/bounded 且 0 匹配；候选已冻结禁改，当前统筹会话无权直接翻转 verdict。

## Discriminator
三条当时已知事实把『真缺陷 vs 假阳性』缩成可验证分支：①finding 自述非已证缺陷，0 匹配来自有界/受限搜索——有界搜索的 0 匹配不构成不存在证明；②同一冻结 head 已有全量测试门 exit0 CLEAN 的真实运行记录，若被指控成员真缺失，新增测试块在 collection/runtime 阶段即会失败，该假设分支已被权威执行记录排除；③被指控缺失者是具名符号/具名文本绑定，可逐条定点定义检索证实或证伪，无需宽搜索。

## Short path
- 逐条给 finding 分类：附具体矛盾证据=已证缺陷（走 REVISE 修复流程，不反驳）；仅『未核到/0 匹配』=未验证假设（进入本方法）
- 对每条 P1 按具名符号做定点定义检索定位 file:line，文本绑定类做两处逐字比对，形成可复核的 counter_evidence
- 确认唯一授权裁决通道：counter_review 仅限 lane owner 会话发起 → 统筹会话把全部证据+精确调用参数投递 owner 收件箱（help, need=block）；不重试被拒通道、不自签翻转、不改冻结候选
- 同步声明合规兜底：审查窗口到期 owner 未响应 → merge_review_start 重建 plan、该单元换新 reviewer 重审；global 整合单元保持 Host 阻塞不绕过

## Stop conditions
- 全部 P1 经定点检索证实存在/逐字一致，且证据已通过授权通道送达裁决方，等待 owner/Host 终态，不再发新探索调用
- 自查发现任一指控属实（成员确实缺失或文本不一致）→ 立即停止反驳路线，按真 REVISE 交 owner 修复流程
- 审查窗口过期且 owner 未响应 → 启动已声明的重建 plan 兜底，结束等待

## Verification
- 每条反证落到具体 file:line 定义或逐字文本比对，第三方可按同一冻结 head SHA 复现
- 确认未修改候选 SHA、未自签/代签 verdict、未拿 full_test/R9 PASS 冒充该单元审查结论
- 对被拒通道（如 counter_review owner mismatch 类命名拒绝）以回执为权限面依据，不重复调用

## Counterexamples
- finding 附具体矛盾证据（签名不匹配、行为断言实败、越界写等）→ 已证缺陷，直接走 REVISE 修复，不做假阳性反驳
- 审查者的否定性搜索回执标完整覆盖（unbounded/complete）仍未命中 → 0 匹配接近可信，按缺失真实处理
- 本会话即 lane owner（有权直接发起 counter_review）→ 直接提交 counter_evidence，无需 help 转交
- 候选未冻结、是本会话可改的开发 diff → 直接修码后重跑门禁，不进入复审裁决
- 全量测试门记录与被审 head SHA 不同、或被审测试不在该门收集范围内 → exit0 记录无法排除『缺失即挂』假设，需另行运行验证
