---
method_id: single-probe-per-named-entry-channel-then-blocked-handoff-71d115ec17a5
name: single-probe-per-named-entry-channel-then-blocked-handoff
description: 在带闸与执行沙箱的系统中，任务点名受管提交的正式入口全集与顺序时，按『清单+单次探针+回执分类』执行：不尝试清单外的入口——任务文本已声明并发 lane、合并槽被占时 main 直写被预先排除，试它必然是浪费探针；每个已列通道只探一次且用该通道的实际入口命令——同一沙箱 EPERM 已关闭该会话全部 git 写通道，不换命令重复探同一把锁；未授权 HOLD 属设计性 fail-closed，不重试；带建议路径的策略类拒绝是改道而非通道关闭。全部通道关闭后立即产出 blocked 交接：逐字回执、冻结候选身份（tree/patch SHA）、最小正规解锁动作交还授权方；lane head 只记真实存在的 SHA；不枚举任何绕行命令。
aliases: commit 被闸拒绝怎么交接, 沙箱不允许写 .git, index.lock Operation not permitted, 所有正式入口都关了别再重试, task_git_commit 返回 HOLD 未授权, 闸门拒绝后改道而不是换命令重试
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3599:7b6eadb59125b895505c
evidence_refs: learning:learn:9919056f712c
created_at: 2026-12-02T13:37:06.573058+08:00
updated_at: 2026-12-02T13:37:06.573058+08:00
---
## Trigger
共享多会话仓库（有合并闸、lane 账本、执行沙箱）中，任务要求落盘一次受管写/提交，任务文本或合同已点名正式入口全集及必需顺序（如先 lane_open 再走 Lane 分支窄提交、或 task_git_commit），并明文禁止绕闸、直写账本、重跑受门禁验证。

## Discriminator
任务文本在执行前已声明判别事实：入口清单与顺序（lane_open→分支窄提交→Host 授权的 task_git_commit）、存在其他 live lane、串行合并槽被占 ⇒ main 直写被预先排除；此后每份拒绝回执自带分类：策略类（lane_main_write_conflict 且附建议正确路径）=改道而非关闭；权限类（沙箱对共享 .git index.lock 报 EPERM）=本会话整条 git 写通道关闭；授权类（task_context_not_active HOLD）=修复在 Host 侧，重试无意义。

## Short path
- git status --porcelain + patch SHA256 与任务值比对：未知量=worktree 是否仍等于冻结候选（N 路径、无 unstaged/untracked）
- 按精确 branch 标识只读查询合并队列/lane 账本：未知量=是否已登记、是否冲突；回执同时机械确认 main 不可直写
- 用精确 branch/goal/paths 执行 lane_open 并 lane_update：未知量=账本登记与状态推进
- 按任务点名顺序探测各通道，每通道仅一次且用实际入口命令：分支上 git commit（遇 EPERM 记通道关闭，不再用 write-tree 等探同一把锁）→ task_git_commit（遇 HOLD 未授权不重试）→ 只读专用 wrapper 源码一次确认有无证据复用开关：未知量=哪个正规通道可用
- 全部关闭时创建任务并置 blocked：逐字回执+冻结 tree/patch SHA+最小正规解锁（Host 签发窄 lease 或可写上下文对同一 tree 落盘）：未知量=如何交接
- 回报 lane ID/version、blocked 原因与未做清单，停止；不枚举任何绕行命令

## Stop conditions
- 某个正式通道成功落盘：HEAD^{tree} 与冻结 tree 逐字节相等且 lane_update 真实 head，即停
- 全部点名通道返回终态拒绝（策略改道已走完/EPERM/HOLD），每份有回执 → blocked 交接完成即停
- 某拒绝点名的修复动作落在本授权范围内（如 index 清理在租约内）→ 离开 blocked 分支，改走单次修复重发

## Verification
- 每个通道关闭都有逐字回执（status+stderr），逐条列入 blocked reason 与最终报告
- lane head 只记录真实存在的 SHA；提交落盘前保持 head=base，不虚构不存在的提交
- 零绕行核查：无 GIT_INDEX_FILE 重定向、无 hook 改动、无直写账本、无 force reset/rebase/push/merge

## Counterexamples
- 拒绝是自述前置失配（如 git_index_not_clean）且 reason 点名的修复在本租约授权内 → 不适用本卡：按 classify-gate-hold-by-repair-locus 做单次修复重发，不写 blocked
- 恢复已被中断的受闸写操作，且持久化任务状态已带各通道关闭台账 → 不适用：先按协调 id 定点读台账并执行既有交接计划，不重新探通道
- 锁错误是 'index.lock: File exists' 的争用而非沙箱 EPERM → 属瞬时争用，适用退避重试，不是通道关闭
- 会话上下文已获 Host 授权/lease 可写 .git（无沙箱限制）→ 直接走正规提交路径，不引用本卡的通道关闭判断
