---
method_id: check-inflight-lane-absorbs-divergence-before-proposing-integration-1cbc342d737a
name: check-inflight-lane-absorbs-divergence-before-proposing-integration
description: 多会话共享仓库中本地 main 与 origin/main 双向分叉（不能快进）、用户问『下一步/要不要 push』或正要规划合并整合时：先别规划自己合并 origin/main——用协调/goal 面找到其他会话点名的在途分支，对其做一次 log＋两侧 ahead/behind 检查；若该分支已有分别锚定 origin/main 与当前 main 的 merge commit（相对两侧均 ahead、behind=0），分叉将随其合入自动消解：建议等待/交接、不重复整合、不动他人活跃的工作树；仅当无在途 lane 或未吸收分叉时才自行规划整合。全程只读核验后给建议。
aliases: main 和远程各有一堆提交先别急着推, 别的会话是不是已经在弄这个了, 推之前先看看别人分支的进度, 共享仓库下一步是等还是动手, 重复合并会不会撞车
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:068f700c-1a64-4f60-97f2-6d84edb963dc:1961:3ede53f0efe0240f228b
evidence_refs: learning:learn:d78a644a3ba8
created_at: 2026-12-19T20:31:54.099810+08:00
updated_at: 2026-12-19T20:31:54.099810+08:00
---
## Trigger
多会话共享仓库中，本地 main 与 origin/main 双向分叉（互有领先落后、不能快进），用户征求下一步建议或正要规划 merge/push 整合动作。

## Discriminator
当轮已可见的三个事实：①协调/goal 面显示另一会话有 active goal，其 checkpoint/任务书逐字点名在途分支名；②对该分支的一次 log 显示存在分别锚定 origin/main 与当前 main 两个 ref 的 merge commit，且分支相对两侧均 ahead、behind=0；③主工作树有他人分钟级 mtime 与观测到的他方工具事件（另一会话正写）。

## Short path
- 一次只读 repo 态探针（status --short --branch + 双向 ahead/behind），解未知量『当前在哪、分叉多深、工作树谁在写』。
- 一次协调/goal 状态查询，解未知量『还有谁在推进、其 lane 分支叫什么』（checkpoint 通常逐字点名分支）。
- 对被点名分支做一次 log＋相对 main 与 origin/main 的 ahead/behind 检查，解未知量『分叉是否已被该在途分支吸收』。
- 已吸收 → 建议=等待该 lane 合入后分叉自解；自己不 push、不改 main，push 决定交回用户；附工作树守卫（他人活跃时不切分支、不清理）。
- 未吸收或无在途 lane → 才转入自行规划整合（合并 origin/main、走审查与授权闸）。

## Stop conditions
- 分叉事实、在途分支吸收状态、工作树归属三项均已由当轮回执测得：建议已完全确定，停止核验，不再全量翻收件箱/历史。
- 分支检查证实另一会话分支已吸收分叉：直接给『等待/交接』建议并停止。
- 无在途 lane 或未吸收：切换到自行整合规划分支后，不再重复查询协调面。

## Verification
- merge commit 消息逐字引用两侧 ref（hash 级），分支相对 main 与 origin/main 的 ahead/behind 由同一轮 git 命令测得，非转述。
- 建议里每个数字（ahead/behind、改动文件数、mtime）都能指回本轮具体回执；结论为只读核验，本轮未做任何状态变更。

## Counterexamples
- 无其他活跃会话/无在途 lane：没人替你吸收分叉，必须自行规划整合。
- 在途分支只合并了一侧（仅锚定 origin/main、仍 behind 当前 main）：不能断言分叉会消解，需重估或提示其先对齐。
- behind=0 可快进，或用户已明确授权『现在就由你 push』：协调检查不是瓶颈，直接走授权路径。
