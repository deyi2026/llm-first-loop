---
method_id: readonly-git-plumbing-under-declared-write-scope-for-candidate-identity-3a452f11a041
name: readonly-git-plumbing-under-declared-write-scope-for-candidate-identity
description: 当会话回执前导已声明受限写范围（仅工作区/缓存目录可写），而待核对的是一个已提交冻结候选的身份（HEAD/main/merge-base/tree SHA、树干净），全部改用纯读 git 管道表达：rev-parse、merge-base、show -s --format='%H %T'；干净度用 GIT_OPTIONAL_LOCKS=0 或 --no-optional-locks 的 status/diff。不把 write-tree、add、stash create 或会刷新索引的命令混入核对复合命令——lane worktree 的 index/锁物理位于主仓 .git/worktrees/<name>/ 下，在沙箱内预期 EPERM。已收到该类 EPERM 一次后也不换命令重探同一把锁，直接换只读管道。
aliases: 沙箱里 git 报 index.lock Operation not permitted 怎么核对, worktree 的 index 在主仓 .git 下被拒写, 不用 write-tree 核对冻结候选 tree SHA, git status 刷新索引被拒写时改 GIT_OPTIONAL_LOCKS 只读, 沙盒 EPERM 后改只读管道核对候选身份
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:2225:32a235142d9eca305834
evidence_refs: learning:learn:ff0ee43e35db
created_at: 2026-12-04T12:51:45.758486+08:00
updated_at: 2026-12-04T12:51:45.758486+08:00
---
## Trigger
回执前导已声明受限写范围（仅工作区/缓存可写）的沙箱会话中，需要对已提交的冻结候选做身份与干净度核对（HEAD/main/merge-base/tree SHA、树是否干净），而该 lane worktree 的 git 元数据物理位于主仓 .git/worktrees/<name>/ 下而非工作树内。

## Discriminator
两个当时已知事实结合：①沙箱前导已声明写范围，②git worktree 的索引/锁按设计写在主仓 .git 下——因此凡实现必然在声明范围外落盘的命令（write-tree、status/diff 的索引刷新、add、stash create）可在首次调用前预测 EPERM；而待核对事实全是既有提交对象的不可变属性，可由纯读管道（rev-parse/merge-base/show -s %H %T）获得，无需任何写。

## Short path
- grep 权威 lane 账本该 lane 的当前行：解决『账本事实是否与任务书一致、verify_ref 是否已有可复用合并资格』
- 一条纯读复合探针取齐身份：git rev-parse HEAD main + merge-base + git show -s --format='%H %T' HEAD；解决『四个 SHA』且全程不写 .git
- 干净度用 GIT_OPTIONAL_LOCKS=0（或 --no-optional-locks）的 status --porcelain：解决『树是否干净』且不触发索引刷新
- 任务书/账本/worktree 三方逐字比对 SHA；verify_ref 空 ⇒ 发起正式 merge_review_start，非空 ⇒ 复用既有资格
- 有界等待 reviewer 终态；PASS 后提交审批申请并回报工具回执原文中的 request_id 与有效期；人工未批不长时间阻塞，到点即汇报待批状态

## Stop conditions
- 任务书、账本、worktree 三方 SHA 逐字一致，且复用/重审裁决完成
- reviewer 回执为终态 PASS 且其 base_sha/head_sha 与冻结候选一致
- 审批申请已受理并取得 request_id+有效期即可交付；人工批准属外部等待，不重试审批工具、不自行批准

## Verification
- tree SHA 必须来自提交对象本身的 %T，且与任务书给定值逐字一致
- reviewer 终态 JSON 的 base_sha/head_sha 与冻结值比对一致
- request_id/有效期逐字取自工具回执原文，不得自造或转述为已批准

## Counterexamples
- 目标是未提交工作树的 tree（候选尚未 commit）：%T 只反映 HEAD，必须 write-tree/stash create，此时应改走可写路径或宿主提权，不套只读偏置
- 环境无受限写范围声明、主仓 .git 可写（普通本地仓）：正常 git 流程即可，无需强制只读管道
- 失败是守卫对命令形态的保守拦截（命令替换/反引号/进程替换）：属于『写成守卫可静态判定的形态』一类问题，换命令写法而非换只读管道
- 只是读取提交历史或文件内容（log/show/cat-file），本就不写：无需本方法介入
