---
method_id: precondition-gate-bounds-stop-scope-drift-outside-gate-disclose-proceed-74cfcdf4f3a1
name: precondition-gate-bounds-stop-scope-drift-outside-gate-disclose-proceed
description: 守护型短 Run 的指令同时含两套规则：枚举的动手前置门（槽主/版本/指针一致性/未合并等逐项可核条件）与泛化的『状态漂移即停止』。只读核查暴露与用户转述不符的现场事实（本地 HEAD≠分支头、工作树有非本任务改动）时，先做二元分类：该偏差是否证伪任一枚举前置？是否与待执行动作的写面相交？双否=门外披露型：照常执行，但在回报/checkpoint/账本三处如实披露偏差事实与不阻塞理由，不静默吞掉也不错误中止合规操作；任一为是=门内停止型：停止上报，不盲重试、不代为修复。用户转述的背景断言（『已核实干净』）不构成前置门，其失真只要求披露。
aliases: 现场和指令描述对不上该不该停, 计划外偏差是中止还是披露后继续, 别人会话改了本地文件还能按计划执行吗, 转述失真如实上报不阻塞操作, 发现工作区被动过先分类再决定
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a880e99e-9067-4ac2-9159-0f4fa3fb97ee:166:0d46b69c15dc90ac9d2b
evidence_refs: learning:learn:d78e4c7bffab
created_at: 2026-12-01T18:15:30.366680+08:00
updated_at: 2026-12-01T18:15:30.366680+08:00
---
## Trigger
指令为带枚举前置门＋泛化漂移停止规则的短 Run；只读核查发现现场与用户转述不符（如 HEAD≠分支头、工作树不干净、疑似他人改动），但所有枚举前置仍逐项成立。

## Discriminator
两个当时即可机械判定的问题：①该偏差证伪了哪个枚举前置（逐字段比对：槽主、队列/lane 版本、head/base/verify_ref、远端 main 是否仍=base）？②它与待执行动作的写面是否相交（队列账本类操作不读不写工作树/本地 HEAD，这可从指令对该动作的限定中预知）？双『否』→门外披露型；任一『是』→门内停止型。

## Short path
- 先逐项核对枚举前置；任何一项失败即按停止规则上报，不进入漂移分类
- 核查暴露转述外事实时，机械列出两个判定：证伪的前置集合=∅？与动作写面相交=否？
- 双否→按原计划执行动作（expected_version 取自最新回执），reason 原文落账
- 回执核验终态与保留字段（终态标记、head/base/verify_ref/paths、槽位清空）
- 在 checkpoint、账本、最终回报三处披露偏差事实及『未阻塞』的依据
- 后续步骤写面一旦触及已漂移区域，立即停止上报

## Stop conditions
- 任一枚举前置被现场证伪（槽主非本会话、版本不符、指针不一致、远端 main 已推进=实际已合并）
- 待执行动作的写面与漂移区域相交（会读写工作树、本地 HEAD 或受脏状态影响）
- 偏差无法当场归类（不确定动作是否触碰漂移面）→停止并报告，不猜测
- 工具拒绝或 CAS 冲突→按指令停止，不盲重试

## Verification
- 动作回执逐字段核对：终态字段、保留字段完整（head/base/verify_ref/paths、preflight 证据）、槽位释放
- 后续 CAS 写的 version 取自最新状态回执而非指令转述值
- 披露内容可在 checkpoint 与最终回报中追溯，与工具回执原文一致

## Counterexamples
- 远端 main 已≠base（合并实际发生）→未合并前置被证伪，属门内偏差：停止上报，不执行释放操作
- 槽主为其他会话→前置证伪：停止
- 待执行序列含 reset/checkout/commit 等触碰工作树的步骤→脏工作树进入写面：先显式处理或停止
- 用户断言本身就是前置之一（『已核实 head=X』而现场≠X）→门内偏差：停止，不当作纯转述失真
- 无法确定动作是否读工作树（契约不明）→停止并报告
