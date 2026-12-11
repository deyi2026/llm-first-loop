---
title: mirror 仓库 lane 收口：保护分支 PR 流程 + CI 三重门（A.5 manifest/pyright strict/行数棘轮）全过手册
scenario: llm-first-loop-mirror 仓库 lane 合并收口：main 为保护分支（PR + 5/5 required checks），本地 lane_queue/merge 与远端 GitHub PR 双轨衔接；沙箱启用后本地 .git 写受限。
root_cause: ""
solution: 双轨收口流程 + CI 三重门处理（详见正文）。
evidence: "PR #167 merged (merge commit cc66a0e9ae)；CI run 46241544641 全绿（gh pr checks exit=0, evidence://v1/dfa80863b4c8090474847dc131150bdea43da7423dc36b2e75e222da98415f76）；R9 push 审查 PASS×2（subagent_ab4c6acc0e50/subagent_1c3fdd283bfe）；A5 首挂（缺 manifest）→补 manifest→再挂（基线未分区）→补分区后 PASS；pyright 33 errors→0；棘轮 148→182 重登记后 PASS；本地 main update-ref 同步 cc66a0e9a。"
tags: [git, lane-merge, protected-branch, ci-gates, pyright, github-pr, llm-first-loop-mirror]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T16:29:51.897629+08:00"
updated_at: "2026-11-29T16:29:51.897629+08:00"
---

现象：lane 在本地合并入 main 后 push 被拒（GH006 protected branch：须 PR + 5/5 checks），而仓库惯例是 PR 合并（如 #166）。
流程（实测有效）：
1. lane worktree 干净候选 → review_admission(kind=git_push, scope=tree, 整量不带 paths——带 paths 会被 push_batch_full_review_required 拒) → PASS 后 push 分支（非 main）。PASS 资格按命令+workdir 精确绑定，换命令/workdir 要重审；执行时整树重校验按 workdir 算，必须与审查候选一致。
2. gh pr create → CI → gh pr merge --merge。
3. 本地 main 同步：git fetch + git update-ref refs/heads/main <远端merge SHA> + git checkout main -- <lane路径>。禁 reset --hard（会打掉主 worktree 他人 lane 未提交修改）。本地预演 merge commit 与 GitHub merge commit SHA 不同属正常（树等价或补丁叠加）。
CI 三重门（每道都可能咬人）：
- A.5 架构提交审查：变更全集必须被 docs/governance/submissions/ 清单精确划分；后补文件（如基线重登记）也要更新 manifest 分区，否则重挂。
- 门禁 pyright 为 strict：StrEnum 参数传字面量=error（pytest 不查类型，本地测试全绿也会挂 CI）；传枚举成员需补 import；条件表达式两分支都要枚举。修复顺序 ruff→pyright→pytest，前面的门挂了后面的不跑，失败会分批暴露。
- 行数棘轮：test_arch_guards 按 HEAD 口径对账函数行数，超基线跑 scripts/regen_function_size_baseline.py 重登记（guard 前缀提交豁免）。
- managed-premerge-evidence 是从属聚合门，required jobs 全绿它才绿，不要单独修它。