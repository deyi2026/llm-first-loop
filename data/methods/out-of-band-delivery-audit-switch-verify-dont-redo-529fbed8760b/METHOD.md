---
method_id: out-of-band-delivery-audit-switch-verify-dont-redo-529fbed8760b
name: out-of-band-delivery-audit-switch-verify-dont-redo
description: 恢复一个曾被写通道阻塞打断的交付任务时，若权威 git 状态显示计划中的产物已经存在（暂存清零、lane 分支 tip 即预期 commit、message 与计划逐字吻合），而代理自身对该写面已被证实 EPERM，说明交付是带外完成的（用户终端等有能力通道）：不要重做交付，切换到审计模式——按任务验收标准逐条核对现有产物（文件集合、message 绑定、与权威副本的字节等价、远端包含关系），把字面要求但实际由带外通道产生的回执项记为已核验的通道偏差，而不是伪造回执或重跑；剩余动作按依赖顺序排在写通道修复（重启）与用户侧动作（rebase）之后。
aliases: 发现活儿已经干完了还要不要重做, 用户终端代提交后的收尾核账, 恢复被打断的交付先查分支上有没有, 验收要受管回执但提交是手工跑的, 被权限挡住后重新接手交付现场
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:817:6f083b49f28ccbfe5170
evidence_refs: learning:learn:142dfa9ae9a1
created_at: 2026-11-29T09:10:18.385048+08:00
updated_at: 2026-11-29T09:10:18.385048+08:00
---
## Trigger
恢复曾被自身写通道故障打断的提交/交付任务：只读 git 状态显示计划产物疑似已带外存在（worktree 暂存清零、lane 分支 tip 出现与计划一致的 commit），而自身对该写面（.git/审计目录）已证实 Errno 1 拒写。

## Discriminator
两个当时已知事实的合取：① 自己对该写面的写入被拒（探针 EPERM 在先）；② 尽管如此 worktree staged=0 且分支 tip 出现与计划逐字吻合的 commit（message/时间戳与昨晚脚本计划一致）——自己写不进却有人写成了，唯一可信解释是带外通道已执行，因此任务从执行模式切换为核验模式。

## Short path
- 重测被损坏命令污染的派生事实：回执含 error/usage 的命令其后附带的数字不可信（本集 dirty_tracked=0 实测为 322）
- 读 worktree 只读事实（index mtime、暂存计数）：自身写面 EPERM 在先而 staged=0，触发带外完成假设
- 读 lane 分支 HEAD 与 git show --stat：核对 commit 是否恰为计划交付的文件集与 message 绑定
- cmp/diff 逐文件核对提交内容与权威副本字节等价
- 查 branch -r --contains 与 main 前进状态，定位剩余腿（未推送、需 rebase 对齐）
- 读任务验收标准，逐条映射到已核验证据；带外执行者完成的字面回执项如实记通道偏差，不伪造受管回执
- 剩余动作按依赖排序，排在写通道修复（宿主重启）与用户侧 rebase 之后

## Stop conditions
- 每个验收条目都已映射到已核验证据或已显式记录的通道偏差
- 所有剩余动作被外部前置（宿主重启、用户终端 rebase）阻塞，转入等待并保存会话级状态

## Verification
- git show --stat 的文件数与计划一致（本集 9/9，+1144/−23）
- 9/9 文件 worktree↔主区副本 cmp 全 SAME 且主区副本未被改动
- HEAD == lane 分支 tip；branch -r --contains 为空确认未推送
- 带外归因与写面 EPERM 证据自洽（自己写不进，产物却存在且时间线吻合）

## Counterexamples
- commit 存在但文件集/message 与计划不符：不是有效完成，转升级/重做路径，不得进入审计模式
- 自身写通道正常且暂存尚未提交：属正常执行路径（按 porcelain 清单收编），不适用带外归因
- 验收条款属合规硬性要求『必须由受管工具产生原始回执』时，内容核验不能替代回执：须走受管通道重做或显式标记不合规
- 交付链由前任 owner 负责且目标分支已在共享远端等于目标 SHA：改用上游合并状态检查方法，无需带外执行者归因
