---
method_id: cross-lane-uncommitted-delta-sync-via-source-worktree-git-state-f5dfdfb3af3b
name: cross-lane-uncommitted-delta-sync-via-source-worktree-git-state
description: 多代理多 worktree（lane）结构下，把另一 lane 未提交的隔离交付精确同步进当前组合基线树时：源 delta 的权威定位面是源 lane 隔离 worktree 的 git status 文件清单 + git hash-object 逐条比对回执 blob 表，而不是当前仓库的文件名搜索、会话 evidence 库搜索或缓存目录枚举——未提交文件不会以『目标 delta』身份出现在任何全局检索面（本集三次宽搜索命中全为无关评测数据/未命中）。先核目标基线与保留项，一次解析源树确切路径，取 delta 清单后双向核对 blob（源 vs 回执表、目标基线 vs 表内基线项）确认纯增量，字节级同步后复核一致并跑定向测试即停。搜索空间从全仓文件名+收件箱+证据库缩成单棵树的 status 清单。
aliases: 同步别的lane未提交改动去哪找, 集成其他会话隔离树交付, 跨worktree精确同步delta, 组合树合入源lane改动, 文件名搜索搜不到未提交文件
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:1936:be4f0497ae1afe32c7e6
evidence_refs: learning:learn:c65b7e7df248
created_at: 2026-12-05T19:28:05.657005+08:00
updated_at: 2026-12-05T19:28:05.657005+08:00
---
## Trigger
任务要求把另一 lane/会话的未提交隔离交付（指令或 checkpoint 给出『见 X 终态/精确 blob 表』）精确同步进当前组合基线树，且目标是多 worktree 组合结构。

## Discriminator
源交付明示『未提交/仅隔离树』（用户指令点名见对方终态回执）⇒ 其文件不可能作为目标 delta 出现在文件名搜索、evidence 库或全局索引的命中里；唯一权威面是源 worktree 的 git 工作区状态：status --porcelain 清单 + hash-object blob 与回执表逐条比对。

## Short path
- 核目标基线：组合树 HEAD/index/待保留文件哈希（本集第 1、3 步已正确完成）
- 一次解析源 worktree 确切路径（coordination_status/goal checkpoint 或 git worktree list），不枚举缓存目录、不读全量收件箱
- cd 源树，git status --porcelain 取未提交 delta 文件清单
- git hash-object 逐文件与源回执 blob 表双向核对（源文件 + 表内基线 blob），确认 delta 为纯增量
- 受限写面用脚本落盘字节级同步（cp）进目标树，复核目标侧 blob 逐条一致 + 定向测试绿，停止

## Stop conditions
- 同步后目标树 blob 与源回执表逐条一致且定向测试通过（含源 lane 自身测试数不回退）
- 源树任一文件 blob 与回执表不一致或缺失 ⇒ 停止同步，回源 lane 裁决，不猜不补写
- 目标基线核对发现非纯增量（表内基线 blob 与目标树不符）⇒ 先解决基线分歧再同步

## Verification
- 对目标树逐文件 hash-object，与源回执表逐条一致
- 目标树 HEAD/index 既有保留项（原 staged 集、既有契约文件）哈希未动
- 定向测试绿，且单独复跑源 lane 测试文件数与源 GREEN 一致

## Counterexamples
- 源交付已提交/已推送（存在共享 commit 或合并基线）⇒ 用 git diff/commit 对比同步，不读对方工作区 status
- 要找的是仓库内已提交的实现文件或设计文档 ⇒ 文件名/精确标识符内容搜索才是正确面，本方法不适用
- 同步对象是需构建的产物（前端 dist 等）⇒ 走构建管线，字节 cp 会产生与源码脱节的产物
- 源 lane 仍在活跃写入同一树 ⇒ 先按并发活性信号判别未接收/进行中（参照共享树缺失复核卡），不立即同步单时刻快照
