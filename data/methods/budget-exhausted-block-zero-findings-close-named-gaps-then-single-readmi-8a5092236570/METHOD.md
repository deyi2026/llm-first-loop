---
method_id: budget-exhausted-block-zero-findings-close-named-gaps-then-single-readmi-8a5092236570
name: budget-exhausted-block-zero-findings-close-named-gaps-then-single-readmit
description: fail-closed 独立审查回执 verdict 为 BLOCK/REVISE，但缺陷计数全零（p0=p1=0）、findings 为空、gaps 数组逐条点名『尚未核实』的具体事实（文件/段落/调用点）时，这代表 reviewer 预算耗尽、核查不完整，而非候选存在缺陷。不要用相同预算原样重发审查（必然同样耗尽），也不要把『未核实』项当缺陷去改候选树（破坏已批准的 tree/SHA 绑定）；应在主会话按权威源码面逐项核掉每个点名的 gap，把带引用的证据打包成 reviewer 可见的辅助材料并配置合理 exclude，候选哈希保持零改动后重新受理一次，PASS 且 p0=p1=0 才续走闸链。
aliases: 审查到点被 BLOCK 但一个真问题没报, gaps 里全是没查完的项, 主会话替 reviewer 把没核的核了, 补证据后重审一次过, 审查跑了几轮都超时怎么办
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:5867:b566a42da5a5b257c1e3
evidence_refs: learning:learn:f6e8f4f9526c
created_at: 2026-11-27T01:14:52.416631+08:00
updated_at: 2026-11-27T01:14:52.416631+08:00
---
## Trigger
fail-closed 独立审查/闸回执：verdict 为 BLOCK/REVISE，p0=p1=0，findings 数组为空，gaps 数组逐条点名未核实事实（具体文件、代码段、调用点或测试前置）。

## Discriminator
同一回执中『缺陷计数全零＋findings 为空』与『gaps 自述式列出未核查项』并存 ⇒ BLOCK 的含义是『没查完』而非『查出了问题』；gaps 列表本身就是剩余未知量的现成枚举，可直接当作待办清单消费。

## Short path
- 解析回执分类：p0=p1=0＋findings 空＋gaps 点名 ⇒ 未知量=『哪些事实未核查完成』，回执已枚举
- 在 verifying worktree 中逐条读取各 gap 点名的精确位置（endpoint 实现体、_target_idle_state 调用点、测试 helper 是否预存、legacy 排序/上限语义），一条读取消解一个具名未知量
- 把逐项证据与文件/行引用打包为 reviewer 可读的辅助材料（如 REVIEW-NOTES），配置合理 exclude；期间零代码改动，候选 tree/SHA256 保持不变
- 重新受理一次独立审查，收到 PASS 且 p0=p1=0 后再续走 push/CI/merge 闸链

## Stop conditions
- 收到 PASS 且 p0=p1=0，本方法结束
- 某 gap 的未知量无法从静态权威面消解（需运行时/生产数据）⇒ 如实列为未决项上报，不得伪造补证
- 核查中确认某 gap 指向真实缺陷 ⇒ 放弃本方法，转入修复/裁决流程
- 同材料同预算复审仍 BLOCK 且 gaps 重复 ⇒ 停止循环，升级为闸契约修复（注入辅助材料/扩预算/人工裁决）

## Verification
- 每个 gap 与一条带文件/段落引用的读取回执一一对应，无遗漏
- gap 关闭前后候选 tree 对象哈希一致（git rev-parse 比对），未污染已批准产物
- 复审回执为 PASS 且 p0=p1=0；后续 CI/门禁正常通过

## Counterexamples
- findings 非空或 p0/p1>0：reviewer 已指出真实缺陷，必须改代码或逐条裁决，不能借『核了一遍没问题』抵消 findings
- verdict 文本与内容计数矛盾且无自解释 gaps（如 REVISE 文本但内容 PASS、SHA 回显异常）：先走转录/回显层归因（既有 revise-with-content-pass 卡），本方法不适用
- gap 未知量依赖运行时行为或生产数据，静态读取无法闭合：如实报未决，不得以源码阅读冒充验证
- 闸契约要求 reviewer 原始核验、不接受外部补充材料：不得自行打包 NOTES，应申请扩预算或按契约重审
