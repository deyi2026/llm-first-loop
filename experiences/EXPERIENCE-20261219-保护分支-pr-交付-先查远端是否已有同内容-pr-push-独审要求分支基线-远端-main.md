---
title: 保护分支 PR 交付：先查远端是否已有同内容 PR，push 独审要求分支基线=远端 main
scenario: llm-first-loop-mirror：本地 main 领先 origin/main 的提交要走 GitHub 保护分支 PR 路线发布；多会话并行时同一批提交可能已被另一会话开成 PR，且 push 独审对分支基线与远端 main 的祖先关系有硬要求。
root_cause: ""
solution: "①动手建分支前先查远端：git ls-remote origin refs/heads/main 'refs/heads/release/*' 与 gh pr list --state open --json number,headRefName ——本次发现另一会话已开 PR #188（release/main-20261219-terminal）携带同样 2 个提交，再建分支就是重复 PR。②review_admission(kind=git_push) 会以远端默认分支为 first-push 锚，锚不是 HEAD 祖先即拒（review_base_behind_main_rebase_first）：先 git rebase refs/remotes/origin/main 再发起审查。③审查 REVISE 时先读码复核 P1 再通知对方（help_request），不要为同一内容另开竞争 PR。④沙箱坑：execute_command 用 workdir=<worktree> 时不能写主仓 .git（index.lock EPERM），git 写操作改用默认 workdir + 命令内 cd。"
evidence: "2026-12-19 实测：ls-remote 显示 refs/heads/release/main-20261219-terminal=d7916c46f，gh pr list 显示 PR #188 OPEN（head d7916c46f，含 4273aa3be/686a163a8）；review_admission start 首次回执 reason=review_base_behind_main_rebase_first（锚 cc891b2d5），rebase 后受理（push_src=f3797493d）；审查终态 qualification=REVISE P0=0 P1=1 P2=3，报告 data/review_admission/subagent_aa81408723a0-git_push.md；editor.py:493-509 读码确认 P1 成立；workdir=worktree 时 git add 报 Unable to create .git/worktrees/.../index.lock: Operation not permitted。"
tags: [git, protected-branch, github-pr, review-admission, multi-session, sandbox, llm-first-loop-mirror]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-19T23:23:22.460403+08:00"
updated_at: "2026-12-19T23:23:22.460403+08:00"
---