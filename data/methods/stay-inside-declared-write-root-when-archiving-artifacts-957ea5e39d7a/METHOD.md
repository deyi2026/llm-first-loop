---
method_id: stay-inside-declared-write-root-when-archiving-artifacts-957ea5e39d7a
name: stay-inside-declared-write-root-when-archiving-artifacts
description: 受管沙盒环境里，每条 shell 回执都打印声明式写边界（如 task roots；write isolation only；reads/network unrestricted）。把本轮运行产物（pytest 临时目录等）归档/搬移前，先按该边界对候选目标路径分类：绝对路径落到当前任务根之外必然 Operation not permitted，属动手前即可预测的失败；而『gitignored 备份』是软约束，在根内 mkdir 一个被忽略的备份目录即可等效满足。移动后必须复验 ignore 状态与工作树干净，不沿用移动前的探测快照；确无根内等效位置时不改写路径重试、不绕沙盒，走正规越界申请。
aliases: mv Operation not permitted 换根内路径, 沙盒写隔离下选归档目标, 临时目录归档进 worktree gitignored 备份, 跨根写入被拒改树内等效位置, Seatbelt task roots 写边界 mv 前分类
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:3530:dbb8e6c115a2b66ae1a6
evidence_refs: learning:learn:180b91a41d8b
created_at: 2026-12-08T07:48:02.902375+08:00
updated_at: 2026-12-08T07:48:02.902375+08:00
---
## Trigger
指令要求把本轮运行产生的临时产物归档/搬移到指定备份位置，且工具回执带有声明式沙盒写边界横幅（task roots / write isolation only）；候选目标路径可能落在当前任务根之外。

## Discriminator
回执横幅自始就声明『写隔离仅限任务根』这一硬事实：拟执行的 mv 用的是仓库根下 data/backups 的绝对路径，而当前任务根是 worktree——失败在执行前可预测；相比之下『gitignored』是软约束，可在根内创建目录满足，移动前的 ignore 探测只是可变状态的一次快照，不是固定边界。

## Short path
- 先就地位移产物清单确认归属：枚举内容确认全为本轮 pytest 的 test_* 临时目录，无他人文件
- 从回执横幅读取写边界，把候选目标分成根内/根外两类
- 优先选根内可满足软约束的位置：mkdir -p 根内 gitignored 备份目录，mv 全程留在任务根内
- 移动后复验：check-ignore 通过、git status 干净、目录大小与内容保全、零删除
- 确无根内等效位置时，不改写路径反复重试，改走正式越界申请通道

## Stop conditions
- 产物已在根内 gitignored 位置保全，porcelain 干净，大小一致，未删除任何文件
- 候选中发现 tracked 或他人/其他 lane 的文件：停止搬移，改走受管提交或原样保留

## Verification
- 移动后对目标执行 check-ignore 并查看 status --porcelain，确认既被忽略又不夹带未跟踪项
- 用 du/目录列表核对移动后树的大小与内容完整，确认零删除

## Counterexamples
- 政策钉死备份金库必须在任务根外且无根内等效位置：不得自行替换位置，应走正式越界申请而非变体重试
- 产物是 tracked 文件或归属其他 lane/他人：无论沙盒如何都不该 mv，改受管提交或不动
- 回执无沙盒横幅或写模式不受限：判别前提不成立，直接 mv 到指定路径即可
