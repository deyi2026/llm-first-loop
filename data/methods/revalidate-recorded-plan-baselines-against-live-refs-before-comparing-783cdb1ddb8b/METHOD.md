---
method_id: revalidate-recorded-plan-baselines-against-live-refs-before-comparing-783cdb1ddb8b
name: revalidate-recorded-plan-baselines-against-live-refs-before-comparing
description: 早前生成的 plan/spec/对账文件中记录的可变状态基线（分支 head、计数、ok 标志）只是生成时点快照。基于它做任何新测量或裁决前，先用一条命令采集当前活值并逐字段比对；不一致字段标记 stale，后续所有 delta、lane base、重开判断以活值为唯一锚，记录值只以『生成时为真、现已过期』表述进报告。禁止同一比较先后按两个基线各量一遍再更正口径——错误口径的数字一旦写进治理报告会误导裁决。冻结不可变制品的记录哈希除外：那是验证契约本身，应逐字复用。
aliases: 旧计划里的head过期了怎么办, 以当前main为准重新量, 生成时ok不等于现在ok, 对账前先看分支走到哪了, 换新基准再量delta
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:4178:0cf15affc74df6c3d599
evidence_refs: learning:learn:20c13e350bbd
created_at: 2026-12-06T12:55:43.179079+08:00
updated_at: 2026-12-06T12:55:43.179079+08:00
---
## Trigger
任务依赖一份早前生成的 plan/spec/对账文件继续工作，其中记录了基线（main head SHA、计数、ok 标志、precondition），需要基于这些记录做新的测量、归属裁决或 lane 重开判断。

## Discriminator
更早的工具输出已直接打印当前活引用（git 的『main / origin/main』行、merge 提交日志），足以证明 plan 记录的可变状态字段已过期；活值与记录值可一次性机械比对，根本不需要先按记录值测一遍再修正。

## Short path
- 直读 plan 精确路径（未知量：计划内容与归档现实是否一致）
- 一条命令采集当前活基线：当前 head/分支/计数（未知量：自计划生成以来状态是否推进）
- 逐字段比对记录基线 vs 活基线：不一致字段标 stale，后续所有测量与重开裁决以活值为唯一锚
- 用活基线完成所需的那一次测量；报告把记录值标注为『生成时为真、现已过期』
- 测量完成即停，不按记录基线再量第二遍口径

## Stop conditions
- 记录基线与活观测一致，记录值可继续作为锚
- 所需 delta/归属判断已用活基线完成一次并核对通过
- 任务问的恰是『自记录基线以来推进了什么』——此时记录 SHA 作为 range 起点是正确用法，直接使用即停

## Verification
- 报告中每个 delta/base/重开数字都能指认其锚是哪一次活观测的输出
- plan 中 main_head_ok 类时点标志被显式标注为生成时事实而非当前结论
- 不存在同一比较在两个基线下各出过一个未作废的数字

## Counterexamples
- 冻结/不可变制品的记录哈希（如本集 manifest_sha256_expected 与归档 sha）：这是验证契约本身，应逐字复用核对，不得当『可能过期』重新推导
- 任务明确要求 diff 出自记录基线以来的推进内容（如 e0b032b81..main）：记录 head 作为 range 起点是正确用法，换成活值反而错
- 活引用当前不可观测（未 fetch/离线快照）：先获取活值再比较；既不默认记录值仍有效，也不凭记忆虚构活值
