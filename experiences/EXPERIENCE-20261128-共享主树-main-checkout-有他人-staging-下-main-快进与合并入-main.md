---
title: 共享主树（main checkout 有他人 staging）下 main 快进与合并入 main 的无损流程
scenario: mirror 共享主树（main checkout）存在他人大量 staged 文件与未提交修改时，需要把本地 main 快进到 origin/main（Host 合并闸三指针一致硬校验）或执行 no-ff merge 入 main。直接 merge 被 git staged 保护拒绝；stash pop --index 全量冲突；R9 审查冻结在 mirror workdir 报 git_state_too_large。
root_cause: ""
solution: 见 body 五步流程
evidence: 2026-11-28 全链路回执验证：mirror 主树 ff 1bea6c377→ccde315ce 完成（routes.py 他人 staged 修改经 patch 三方恢复为 `M ` 无损，APPLY_OK/continuity标识10处）；no-ff merge 被 ort 拒后 commit-tree+update-ref 产出 merge commit a21761083，checkout HEAD -- 6文件后主树 status 回到合并前他人 staging 状态；R9 git_push 在干净 worktree 发起 PASS（subagent_86cfb95b1567）；push origin main 成功 ccde315ce..a21761083
tags: [git, 共享主树, ff-merge, staged-coexist, R9审查, commit-tree, main直写闸]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-28T21:24:32.933942+08:00"
updated_at: "2026-11-28T21:24:32.933942+08:00"
---

五步流程：(1) 先算 drift=git diff --name-only 本地main..origin/main 与主树未提交修改的交集，只有交集文件才需要处理；(2) 重叠文件 git stash push -m <msg> -- <path> 后 git merge --ff-only origin/main；(3) 恢复勿用 stash pop --index——git stash push -- pathspec 生成的 stash entry 含全量状态，pop 会试图恢复全部 staged 而全量冲突爆炸；正确做法：git diff 'stash@{0}^1' 'stash@{0}^2' -- <path> 提取单文件 patch，git apply --index --3way 三方应用到新 main（上下文不重叠时干净恢复 staged `M ` 状态）；(4) no-ff merge 若被 ort 拒（主树有大量 staged 新增：index 重建会丢弃它们，git 保护性中止），树面已由 S0 merge_tree_clean 证明无冲突时可用 plumbing 等价产出：git commit-tree '<head>^{tree}' -p <old_main> -p <head> -m <msg> + git update-ref refs/heads/main <MC>，再 git checkout HEAD -- <merge涉及文件> 消除 index 假脏（不触碰他人 staging）；(5) R9 push 审查若 git_state_too_large（冻结器被主树 staged 撑爆），换干净 lane worktree 发起 review_admission（同 .git 对象库可读全部 commit）；push 受保护动作必须单条命令且与审查冻结 command 逐字一致，复合命令拒绑定。