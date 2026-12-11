---
method_id: before-write-rejection-closes-negative-clause-07974363dc2b
name: before-write-rejection-closes-negative-clause
description: 带负测的验收脚本里，『必须被拒』与『状态未变』常被当成两个未知量分别取证。先按失败类别裁决：凡回执能机械证明门在写入发生前拦截（noclobber 的 cannot overwrite existing file、版本冲突回执明示本次未写入、授权拒绝明示未写入），拒绝回执本身即同时闭合『被拒』与『未改』，不要再发同形态的重复读取补证——长跑中的精确重复读会被连续性复用层拦截，只回不带内容的 evidence_ref 句柄并触发 repeat_guard。仅当契约明确要求内容级新鲜回执时，花恰好一次异形态只读读取（cat 或改参数）。
aliases: 负测被拒后还要复验内容吗, 复用回执没带内容行怎么办, 拒绝回执算不算未写入证明, 验收负测证据收口, 不能覆盖已有文件的报错算数吗
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:f8ae6646-a7cf-44ee-83e8-7f19cdd39d5d:28:054458fbee99bf714a77
evidence_refs: learning:learn:586eca482371
created_at: 2026-11-28T19:49:19.323844+08:00
updated_at: 2026-11-28T19:49:19.323844+08:00
---
## Trigger
执行带负测步骤的验收/契约脚本：某步预期确定性拒绝，任务书同时要求证明『拒绝且状态未变/无文件残留』，手上刚取得该拒绝回执，正准备再验证状态未变。

## Discriminator
拒绝回执是否属『先于任何写入』的确定性拦截类：noclobber 重定向被拒（cannot overwrite existing file，发生在命令执行前）、版本冲突回执明示『本次未写入』、授权拒绝明示『（未写入）』均机械证明未改动；超时、进程被杀、部分生效类失败不属于此类，不证明未改。

## Short path
- 负测探针只发一次调用，取得拒绝回执
- 按失败类别归类：是否先于写入的确定性拦截
- 若是，『未改/无残留』子句由该回执直接闭合，引用回执进入下一步，不再重复读取
- 若确需内容级新鲜回执且发出了精确重复读，得到只含 evidence_ref 的复用回执时不要原样重发：要么引用该 evidence_ref（store 已断言此前 observation 仍当前），要么改用一次异形态读取（如 cat）
- 登记全部原始回执，继续下一验收步骤

## Stop conditions
- 拒绝回执已归类为先于写入的确定性拦截，负测子句闭合
- 契约要求的内容级回执已由一次异形态读取取得

## Verification
- 回执措辞或机制必须显式/机械证明未写入（cannot overwrite existing file / 本次未写入 / （未写入））；含糊类失败必须改为实测当前状态
- 补证读取必须异形态（不同工具或参数），避免再次触发精确读复用与 repeat_guard
- 探针不得走无写入隔离的通道：普通无 noclobber 的重定向即使『失败』也不构成先于写入的证明

## Counterexamples
- 拒绝是超时/中途被杀/部分生效类失败，写入是否发生未知——必须实测当前状态，不能拿回执当未改证明
- 契约逐条要求每步新鲜内容回执——方法仍适用，但按『至多一次异形态读取』执行而非零读取
- 负测目标本就是要验证 shell 层行为本身（如 noclobber 语义）——此时内容复验是测试对象的一部分，不按本方法省略
