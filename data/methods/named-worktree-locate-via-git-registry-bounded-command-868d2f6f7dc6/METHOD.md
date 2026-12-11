---
method_id: named-worktree-locate-via-git-registry-bounded-command-868d2f6f7dc6
name: named-worktree-locate-via-git-registry-bounded-command
description: 多 worktree 仓库中定位任务具名的工作树/分支（或任何被一等 registry 枚举的工件）时，定位命令应是对 git registry 的一次按名有界查询（worktree list + branch --list），无命令替换、无逐 worktree 迭代、无全树 find；同谱系前轮回执展示过的成功定位形态优先原样沿用，仅剥离被哨兵具名拒绝的触发形态。registry 命中即得路径/分支/HEAD，后续读取全部定点化；registry 查不到才升级为限定范围的文件系统发现。反模式：定位命令捆绑 $(…|awk…) 逐项迭代或无界 find 重试。本集对照：有界 registry 查询一次命中，替换掉 1 次哨兵拒绝 + 1 次 60s find 超时。
aliases: 多worktree仓库找任务分支在哪个目录, 定位命令find全树遍历超时, 查注册表就够别全盘找, 哨兵因命令替换形态拒了怎么改写定位, 具名工作树的路径分支HEAD一次查清
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:2917:b38c22fbe003aca63dd1
evidence_refs: learning:learn:465024aaf980
created_at: 2026-12-06T07:24:03.946264+08:00
updated_at: 2026-12-06T07:24:03.946264+08:00
---
## Trigger
需要在多 worktree/多环境仓库中定位任务文本具名的 git 工作树/分支；或上一轮定位命令已被保守哨兵按命令形态拒绝、或因无界遍历超时需要重试。

## Discriminator
任务文本已把目标具名为『某独立工作树/分支』——git worktree list / branch --list 是一等、成本 O(worktrees) 的枚举面；同谱系前轮回执已逐字显示同类 `git -C $R worktree list` 定位成功；哨兵回执已点名触发形态（命令替换/进程替换）。这些当时已知事实把候选空间从『全 worktree 集合的 find 枚举』缩成一次 registry 查询。

## Short path
- 把未知量收窄为『具名 worktree 的路径/分支/HEAD』；沿用前轮回执已证明的无命令替换形态，一次执行 git worktree list + branch --list 模式匹配
- 从回执逐字取目标路径与 HEAD，后续 shasum 修复文件、读 evidence 回执等全部在该 worktree/iso 内定点执行
- 涉及 dist 切换时：官方构建→切换→服务侧拉取资产逐字节 sha 与构建产物对账
- 全程不再出现全树 find、命令替换或哨兵触发

## Stop conditions
- registry 查询回执已给出唯一具名目标的路径+分支+HEAD
- 修复文件 sha 与权威前轮回执逐字一致
- 服务侧资产 sha 与构建产物一致（涉及 dist/装配任务时）

## Verification
- 定位回执逐字包含目标 worktree 路径/分支/HEAD，零 not-found
- 定位阶段零哨兵触发、零超时（对照本集基线：1 次拒绝 + 1 次 60s 超时）
- 命令静态形态可判定：无命令替换、反引号、进程替换

## Counterexamples
- 目标不是 git/registry 管理的工件（宿主任意散落目录/文件）——worktree list 无答案，有界 find 才是对的第一跳
- registry 查询为空且目标理应存在（worktree 已被 prune/未注册）——需升级为限定根目录的文件系统发现，registry-first 不足
- 定位后的未知量是内容级（哪个文件包含 X、几何哪里错）——worktree list 不缩小内容空间，应改用词干/内容检索方法而非本方法
