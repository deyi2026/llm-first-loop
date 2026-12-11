---
method_id: classify-gate-hold-by-repair-locus-checkpoint-when-repair-exceeds-grante-c72c6c4aa0b4
name: classify-gate-hold-by-repair-locus-checkpoint-when-repair-exceeds-granted-scope
description: 受管/守护写入口返回自描述前置失配拒绝（如 git_index_not_clean）而非权限类报错时，把回执自身当判别面，按『reason 命名的修复动作是否落在本次租约/授权的变更范围内』分流：授权内→机械译成拟补项后单次修复重发；越权（需清理 index、改文件等租约外动作）→不当场修、不重发、不绕过，直接采信回执对副作用的显式宣告（未推送/未合并/未发布）替代补充探查，落可恢复 checkpoint：记拒绝 reason、冻结候选身份（CAS/SHA）、精确恢复条件与『恢复动作超出本授权』声明；Goal 保持 active、不写 blocked 终态，修复交还授权方。
aliases: 闸门说索引不干净该不该当场修, 修复超出授权就挂起交回授权方, HOLD已宣告未推送未合并还要再查吗, 租约没授权清理暂存区怎么收尾, 被拒后落可恢复账不写终态
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2588653e-b1f6-434b-b759-7a179d213ee4:55:f4062573b192646f2182
evidence_refs: learning:learn:3327bfa4b4c7
created_at: 2026-12-01T18:36:26.624964+08:00
updated_at: 2026-12-01T18:36:26.624964+08:00
---
## Trigger
持有签名租约/授权的受管提交或写入口返回带命名 reason 的 HOLD/拒绝（前置失配类，如 git_index_not_clean），而非权限类（EPERM/denied）错误；任务书或租约已限定本 run 的可变更范围。

## Discriminator
两个当时已在场的事实：①拒绝 reason 指向的修复（清理 index/恢复冻结候选）落在授权清单之外；②回执已显式宣告副作用状态（未推送、未合并、未发布）。①决定走挂起而非修复重发；②使额外的只读核探成为 post-sufficiency 冗余动作。

## Short path
- 调用受管入口本身；若任务书已声明该入口自校验为准，跳过已知必败的普通通道探针
- 收到 HOLD：逐字提取 reason 与副作用宣告，立即停止该通道，不重试不换姿势
- 判类：reason 命名的修复在授权内→译成『拟补项=取值』并单次修复重发；在授权外→进入挂起分支
- 挂起分支：以回执副作用宣告为效果终值，落可恢复 checkpoint（失配描述 + 冻结候选 CAS/SHA + 授权方可执行的恢复条件 + 恢复动作超出本授权的声明）
- 保持 Goal active / Task in_progress，结束 run，不写 blocked 终态

## Stop conditions
- checkpoint 已含拒绝 reason、冻结候选身份、精确恢复条件与授权边界声明，Goal 保持非终态
- 若判类为授权内：单次修复重发成功且回执核对完成即停，不做多余确认
- 全程零重试、零换姿势、零绕过、零越权状态修复

## Verification
- 由回执副作用宣告（或权威回执）确认未提交/未推送/未合并，本 run 无任何写副作用
- checkpoint 内容足以让授权方独立执行恢复（含精确核对动作与验收标准）
- 检查轨迹中无同一入口的重复调用或参数变体重试

## Counterexamples
- reason 命名的修复在授权内（缺字段、CAS 版本重读后可补）→走单次修复重发，不落 checkpoint
- 拒绝是权限类（EPERM/permission denied）→不适用本卡，按权限域终局/结构-姿势分类处理
- 回执未宣告副作用且效果确实未知→先做有界只读核对（Git HEAD/lane 回执）再落账，不能直接采信回执
- 任务书明确要求先做普通通道探针取证→该探针不是摩擦，应保留
