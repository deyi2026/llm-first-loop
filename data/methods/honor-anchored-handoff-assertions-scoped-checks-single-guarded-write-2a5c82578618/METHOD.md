---
method_id: honor-anchored-handoff-assertions-scoped-checks-single-guarded-write-2a5c82578618
name: honor-anchored-handoff-assertions-scoped-checks-single-guarded-write
description: 权威交接书已带锚点（file:line、schema 条款）预断言关键前置事实，明确『立即执行、不做重复分析』，并把剩余核查收敛为具名最小集时：把断言当已验证输入，只执行被点名的只读核查（每项一次），然后做唯一一次受机械护栏保护的写入（version CAS/事务拒绝，冲突回执自带重取语义）；写后以写前快照为基线回读逐字段确认。不要为『合法性/授权』等已被预回答的未知量去猜路径读源码复核——CAS 护栏才是针对并发陈旧的正确防线。与 realign 全量三方核对卡互补：那张适用于物理状态已被外部改变、职责仅登记；本卡适用于断言已预验证、职责是执行状态迁移本身。
aliases: 交接书说别重复分析还要自查吗, 宿主已核过的事实要不要重新推导, 带出处的结论能不能直接照做, 派工让马上登记时先核什么, 过度复核已给定结论
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:6641:2a7f94118d6c82fe3f1b
evidence_refs: learning:learn:bf4b304173a4
created_at: 2026-12-06T19:20:42.125808+08:00
updated_at: 2026-12-06T19:20:42.125808+08:00
---
## Trigger
权威交接书（宿主/owner 派工）已带可查锚点预断言前置事实（迁移合法性、lease/scope 有效等），明确指示不做重复分析，且把剩余核查收敛为具名最小集（如 idle + 账本当前态），目标动作是有机械护栏的受管写入（version CAS）。

## Discriminator
同一未知量在任务文本里已有权威结论+可查锚点+明确的『勿重复分析』指令；写入本身受 expected_version 类护栏保护且冲突有明确回执语义。此时该未知量已被预回答，剩余未知量只有交接书点名的核查项，无需从源码重新推导。

## Short path
- 读受管对象账本最新记录：核 version 仍等于交接书给定值、status 为预期态、关键字段一致（委托核查①）
- 跑一次协调面占用/idle 查询（委托核查②）；任一不符即停写并回报差异
- 执行唯一写动作（如 lane_update 只传 status 与 expected_version）；若 CAS 冲突回执带 current_version，先重读再评估，不覆盖写
- 回读新版本记录与只追加事件流，以写前快照为基线逐字段比对，确认仅目标字段变化
- 出回执即停止，不启动交接书未授权的后续动作

## Stop conditions
- 任一被委托核查不符（version 前进、status 非预期、非 idle、工作树脏）→ 不写，回报精确差异
- CAS 冲突回执出现 → 按 current_version 重读重估，不硬写
- 已取得交接书要求的成功回执（如新版状态生效）即停止

## Verification
- 写后回读：branch/base/head/worktree/owner/goal/paths/contract_changes/verify_ref 与写前快照逐项一致
- 事件流只新增一条本次写的事件
- 候选工作树仍 clean、HEAD 不变
- 字段比对以写前账本快照为基线（每对象一条当前态的账本勿用 None 基线，避免全字段伪差异）

## Counterexamples
- 断言无锚点或来源非权威（仅凭会话 id 声称权限——本仓库明文 owner_session_id 仅显示不作鉴权）→ 必须自查
- 写动作不可逆且无机械护栏（无 CAS/无事务拒绝）→ 即使有交接断言也先独立核实
- 被委托核查结果与断言矛盾（账本 version 已前进、状态不符）→ 断言已过时，停下重估而非照断言硬写
- 交接书本身把『读源码确认』列为委托核查项 → 那是应执行的未知量，不得以『别重复分析』为由跳过
