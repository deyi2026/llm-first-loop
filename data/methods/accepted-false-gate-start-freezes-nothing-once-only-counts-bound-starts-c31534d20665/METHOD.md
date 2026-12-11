---
method_id: accepted-false-gate-start-freezes-nothing-once-only-counts-bound-starts-c31534d20665
name: accepted-false-gate-start-freezes-nothing-once-only-counts-bound-starts
description: 准入/门禁类调用（review_admission、merge_review_start 等）返回 accepted:false，而任务合同带『同一冻结候选仅一次』类次数约束时，先用回执字段集做状态会计：拒绝回执若不含任何绑定标识（child_id、candidate_sha256、push/merge 锚点），说明本次调用未冻结材料、未启动审查，不消耗次数预算——按 reason 命名的维度机械更正参数后立即重发，把 accepted=true 的那一次记为唯一消耗的一次；两份回执的字段差异本身就是『仅一次仍成立』的汇报证据。若拒绝回执已含 child_id 或部分绑定标识，则按已消耗/半启动处理，先走 status/清理通道，不得盲目重发。
aliases: 门禁被拒算不算消耗一次, start被拒还能再发吗, 同一候选仅一次怎么计数, 拒绝回执没有child_id还算数吗, 审查受理失败后重试合规吗
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:63ac6c28-533d-4f7a-98f3-0b4e311f6fee:79:2b111f00f1395c9a47fa
evidence_refs: learning:learn:3ec1c5bfab19
created_at: 2026-11-30T09:29:01.266132+08:00
updated_at: 2026-11-30T09:29:01.266132+08:00
---
## Trigger
任务合同含『同一冻结候选/同一目标仅一次』类次数约束，且门禁 start 调用刚被 accepted=false 拒绝，需要裁决能否立即更正重发而不违反约束。

## Discriminator
对比回执字段集：拒绝回执仅有 accepted:false+reason，无 child_id/candidate_sha256/冻结锚点等任何绑定标识；受理回执必然携带这些标识（start 产出 child_id 供 status 查询）。绑定标识整体缺失 = 该次调用在门禁账本上未发生。

## Short path
- 读拒绝回执，核对是否缺失全部绑定标识（child_id/candidate_sha256/anchor）
- 确认无标识 ⇒ 判定该尝试未冻结材料、未启动审查，不占用『仅一次』预算
- 按 reason 命名的维度机械更正参数（如移除 paths、改 scope）
- 立即重发 start，以 accepted=true 回执作为唯一计入次数的一次
- 汇报时如实列出被拒尝试，并用两份回执字段差异佐证约束未被违反

## Stop conditions
- 出现 accepted=true 回执（child_id/candidate_sha256 在手）⇒ 次数已消耗，转入 status 等待/查询协议
- 拒绝回执含 child_id 或任何冻结标识 ⇒ 视为半启动，先查 status/清理，不得直接重发

## Verification
- 重发后受理回执的 candidate_sha256/锚点与任务申报的冻结候选一致，材料未被替换
- 汇报中对照拒绝回执（无绑定标识）与受理回执（有绑定标识），证明『仅一次』成立且无隐瞒

## Counterexamples
- accepted=true 但审查终态为负/fail：次数已消耗，不得对同一冻结候选再次 start
- 拒绝回执已带 child_id 或部分冻结标识：材料可能已冻结，按已消耗处理而非空操作
- 合同本无次数约束：本会计规则无适用对象，仅需按 reason 更正重发（参数更正机制另有专卡覆盖）
