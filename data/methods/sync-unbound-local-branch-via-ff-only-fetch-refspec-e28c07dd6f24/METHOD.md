---
method_id: sync-unbound-local-branch-via-ff-only-fetch-refspec-e28c07dd6f24
name: sync-unbound-local-branch-via-ff-only-fetch-refspec
description: 用户要求把本地分支并入/同步到远端同名分支（如『并main』）时，先确认该分支是否被任何 worktree 检出。若主检出区 HEAD detached、分支无绑定，用 git fetch <remote> <branch>:<branch>（refspec 不带 + 前缀，仅允许快进）：一条命令同时刷新 remote-tracking ref 并推进本地分支，不触碰工作区与脏文件，非快进会被 git 自动拒绝。禁止 checkout+pull（会把 detached 工作态卷入分支切换）、禁止 update-ref/branch -f（无快进保护）。完成后以双端 rev-parse + ahead/behind 0 0 核验，并落账『未触碰』清单。
aliases: 把本地 main 拉到远端, 本地分支落后远端怎么补, HEAD 游离时更新分支, 保留脏文件同步 git 分支
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a9b5778e-4414-47cb-966f-b4616f7316fb:2718:1238e6f6b50e7d1e7993
evidence_refs: learning:learn:d56623fd0f06
created_at: 2026-11-30T08:33:40.885859+08:00
updated_at: 2026-11-30T08:33:40.885859+08:00
---
## Trigger
用户下达分支同步类指令（『并main』『把本地 main 拉到远端』），且上轮账本留有冻结/落后等时间戳假设；目标分支当前是否被检出、远端真值如何均未在本会话实证。

## Discriminator
worktree 绑定探测（HEAD attachment + git worktree list）：目标分支未被任何 worktree 检出、主检出区 HEAD detached ⇒ 直接 fetch 进分支是安全的原子操作；账本里的远端 tip/冻结声明只是时间戳假设，本会话 fetch 实测结果才是真值。

## Short path
- 读最近账本，把上轮对远端 tip、冻结状态、遗留的断言记为待证假设（未知量：远端真值是什么）
- 一条三指针探测：rev-parse HEAD/main/origin/main + 脏文件数 + ahead/behind（未知量：本地 refs 与工作树现状，确认账本所称 refs 已陈旧）
- 绑定探测：HEAD attachment + git worktree list（未知量：目标分支能否安全移动 ref；detached 且未被检出⇒可以）
- git fetch origin main:main（无 + 前缀）：一条命令同时实证冻结是否解除、并把本地分支快进到远端；非快进会被自动拒绝（未知量：能否无损快进）
- 核验：双端 rev-parse 相等、ahead/behind 0 0、脏文件数未变
- 落账（遗留清理 + 未触碰清单）并答复用户

## Stop conditions
- fetch refspec 被拒（本地分支有独有提交或分叉）→ 停止，不加 + 强推，报告拓扑请用户裁决
- 发现目标分支正被某 worktree 检出 → 不走本方法，改用 merge --ff-only 路径
- 用户真实意图是推进 detached 检出区本身（更新工作区代码）→ 停止并转 stash/checkout 流程，先确认

## Verification
- 双端 rev-parse 相等且 ahead/behind = 0 0（或 merge-base --is-ancestor 通过）
- fetch 后 origin/main 与账本此前记录的远端 tip 一致（交叉验证拿到的是所称远端）
- 工作树脏文件数与 HEAD 前后不变，作为『未触碰』证明

## Counterexamples
- 目标分支正检出在主工作树且带未提交修改：fetch 进分支会挪绑定 ref，index/工作树会错位，须用 merge --ff-only（见 advance-checked-out-branch-via-ff-only-merge 卡）
- 本地分支领先或分叉远端（存在本地独有提交）：无 + refspec 被拒是保护信号；加 + 会回退丢提交，属破坏性操作
- 多 remote 环境：先钉死权威远端再比较，origin 不必然权威（见 pin-authoritative-remote-before-sync-comparison 卡）
- 用户要的是把 detached 检出区/脏工作树的内容推进到新 main：需要 stash+checkout 流程，本方法刻意只动分支 ref、不碰工作树
