---
method_id: physical-identity-from-authoritative-bindings-not-stale-sources-3d2a76b3260b
name: physical-identity-from-authoritative-bindings-not-stale-sources
description: 既有受管对象（lane/worktree/运行代码）的每个物理身份事实必须逐字取自当前权威绑定：lane 记录的 worktree/head/branch 字段、运行解释器 import 根钉出的 .releases/<main_sha>/src、以及争议文件的 sha256 逐字节对比；不得从上一轮任务命名类比构造路径，也不得把可能 detached 的镜像检出的所见内容（文件有无、行数）当作 main 或运行版的证据。命令与工单中每项身份前提先绑定权威来源再行动；发现与旧前提冲突时发正式更正。
aliases: 猜路径后git找不到目录, 拿上一轮记忆拼路径, 运行时实际跑的哪份代码, 现在读的工作树是不是main, 账本物理绑定字段直接照抄, 解释器import到哪个检出目录
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:7666:3fd509132c6bd2e143d8
evidence_refs: learning:learn:486c249af188
created_at: 2026-12-08T03:39:34.543856+08:00
updated_at: 2026-12-08T03:39:34.543856+08:00
---
## Trigger
在含 .worktrees/.releases 与多 lane 的受管仓库里，需要对既有 lane 的工作树执行 git/读取命令，或在工单、结论中断言「运行的是哪个版本」「某文件属于 main 还是候选」时。

## Discriminator
当时已可得的判别事实：① 受管记录回执逐字打印 worktree 路径与 head_sha/branch——权威答案在发出猜测命令前就在手；② 待引用的镜像检出 rev-parse 显示 detached 于既非登记 main、也非候选 head 的 sha，其内容当即丧失作为 main/运行版证据的资格；③ 运行解释器的 import 根直接指认 .releases/<main_sha>/src。任一事实都能把「候选物理身份」从多个猜测缩成一个可验证来源。

## Short path
- 先查受管记录，把 worktree/head/branch 字段逐字复制进后续命令（未知量：权威物理绑定）；禁止用记忆里旧任务名拼路径。
- 在该精确路径上执行 rev-parse/status，核对退出码 0 且 head 与记录一致（未知量：物理状态吻合）。
- 对「运行哪版/文件归属」类断言：先解析运行解释器 import 根（.releases/<main_sha>/src），再对争议文件与候选副本做 sha256 对比，然后才下结论（未知量：运行代码身份）。
- 工单派发前逐项核对本轮前提均有权威来源；与上一轮工单冲突的前提发正式更正，随后停止。

## Stop conditions
- 所有身份前提已绑定权威来源且回执吻合（路径有效、head 一致、sha256 对比完成）→ 转入正常 CAS/派工，不再追加身份类探查。
- 对象为本轮新建、无记录可查时，路径命名属创建决策，不适用本方法。

## Verification
- 每条 git/读取命令的路径逐字来自记录字段，退出码 0，且 head/tree 与记录一致。
- 运行版断言附 import 根或 .releases 绑定证据，并给出争议文件的 sha256 对比结果。
- 工单前提与上一轮逐项比对，任何身份变化有正式更正回执而非沉默修改。

## Counterexamples
- 新建 lane/worktree：尚无记录，路径命名是创建决策，不受此约束。
- 记录字段与物理证据冲突（如外部已 move 而 CAS 未更新）：把冲突当未知量做 reconcile，既不盲信字段也不改回猜测路径。
- 目标本身就是那份镜像/快照检出时，其内容当然是对它自身断言的有效证据。
