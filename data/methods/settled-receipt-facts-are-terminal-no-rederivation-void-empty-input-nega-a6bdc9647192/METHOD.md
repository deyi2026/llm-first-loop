---
method_id: settled-receipt-facts-are-terminal-no-rederivation-void-empty-input-nega-a6bdc9647192
name: settled-receipt-facts-are-terminal-no-rederivation-void-empty-input-negatives
description: 收口/对账任务中，当决定性验收事实已被某条权威回执显式断言（回执内含逐字结论标记：祖先校验 OK 行、verified_generation/ok 字段等），该回执即为终局证据：不再自写脚本重推导，也不为补证据发起多余写操作；同一被门禁拒绝的写绝不原样重试。若仍做核查且核查脚本自身回执显示关键引用变量为空/结构化失败，其否定输出是无效测量而非反证——立即作废并回退到已定回执，不得据此连续变换脚本重试。只有回执未覆盖的缺项才做有界只读核查（每事实至多一次）。
aliases: 结论已在回执里还要不要重查, 脚本输出假阴性怎么排查, 收口对账重复造证据, merge-base 已通过仍重复确认, 被门禁拦的主线提交该不该重试
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:b81d97a3-af1f-463a-9f1f-ac9cf885c32b:967:f6d4b15e4b1c8156b2dd
evidence_refs: learning:learn:f5e269a0b0fd
created_at: 2026-12-01T12:26:35.469085+08:00
updated_at: 2026-12-01T12:26:35.469085+08:00
---
## Trigger
收口/终态对账任务的验收事实核验阶段：合同已限定证据来源为既有回执或持久化 ref，而某决定性事实已被一条权威回执显式断言，或一个自写核查脚本的回执显示其关键引用输入为空。

## Discriminator
当时已见的回执中存在该事实的显式结论断言（如 fetch 回执逐字打印两个 PR head 的祖先 OK 标记；部署回执含 verified_generation=475/ok）；以及后续脚本回执中引用变量打印为空（origin_main=空）却输出 False——空输入下的否定是结构性无效，不构成反证。

## Short path
- 把合同验收项逐条映射到手上回执中显式断言该事实的字段/标记行
- 已被回执断言的事实记为已核，跳过一切重推导脚本与补证据写操作
- 仅对无回执覆盖的缺项各做一次有界只读核查；核查回执若显示引用变量为空，作废其结论并回退已定回执
- 以官方收口 API 完成收口，理由逐项引用回执原文字段

## Stop conditions
- 目标事实已在权威回执中被逐字断言 → 该事实的核查即刻终止
- 全部验收项均有本会话回执或持久化 evidence ref → 立即执行收口写
- 自写核查回执显示关键引用变量为空/结构化失败 → 结论作废，最多修复重试一次，否则回退已定回执

## Verification
- 收口理由中每条事实都能指出具体回执及其中逐字对应的断言行/字段
- 除官方收口写外零写操作、零被拒命令、零对已决事实的重复核查调用
- 最终结论与最早断言该事实的回执一致，无由空输入脚本引入的反转

## Counterexamples
- 事实只出现在过期摘要或口头转述、无任何权威回执时：必须真实核查，但每事实限一次
- 合同明确要求新生成的独立验证回执（evidence_required 指向新回执）时，旧回执不足为凭
- 自写核查的否定结果被第二个独立来源佐证时，按真实回归处理，不得作废
- 回执断言早于后续写操作/新 fetch、事实可能已过期时，允许一次复核而非直接采信
