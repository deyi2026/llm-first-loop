---
title: 提「直接 push main 到 origin」方案前必须先核远端分支保护（实测 GH006：enforce_admins + PR + 5/5 checks）
scenario: "2026-12-19 用户要求把本地 main（686a163a8，领先 origin/main 15 提交）推到 origin。我给出 A（干净 worktree 直推）/B/C 三个选项并连做三轮 push 独审（#1 sha_mismatch、#2 本地回执闸、#3 通过）；#3 通过本地全部闸后被 GitHub 拒：GH006 Protected branch update failed for refs/heads/main。"
root_cause: 远端 main 是保护分支（enforce_admins=true、必须走 PR、5 个 required status checks），仓库既有卡 EXPERIENCE-20261010-main-a-5-v0-6-28 与 EXPERIENCE-20261129-mirror-仓库-lane-收口-保护分支-pr-流程-ci-三重门-a-5-manifest-p 早已记载「直接 push 必被拒，正确路径是分支→PR→CI→merge」。我在给方案前既没有只读核验远端保护策略，也没有先检索这些卡，导致选项集里缺了唯一可行路径，三轮独审耗在一条不可能成功的路径上。
solution: "① 任何「push 到 origin/main」任务，先做只读核验：gh api repos/<owner>/<repo>/branches/main/protection（看 enforce_admins / required_pull_request_reviews / required_status_checks），并 search_records 查「保护分支 PR」。② 若必须走 PR：干净 worktree 建分支 → review_admission(git_push, scope=tree, 不带 paths) → push 分支（非 main）→ gh pr create → 等 5 个 required checks → gh pr merge --merge → 本地 git fetch + git update-ref refs/heads/main <远端 merge SHA>（禁 reset --hard）。③ A.5 门要求 PR diff 里恰好一份 docs/governance/submissions/*.json manifest 精确划分变更全集（含 manifest 自身）；本次 15 提交 / 39 文件范围内没有任何 manifest，PR 路线需先补 manifest。④ 直接 push 被远端拒时不要试图绕（--force / 改保护设置 / admin bypass）：enforce_admins=true 时 owner 也绕不过。"
evidence: "gh api 分支保护回执 evidence://v1/9dec7c2b9a82c747bcc0e0481d9e77a7c38d30f5489c39277f9ca6153ddc5c0b（enforce_admins=true；required_pull_request_reviews；5 个 contexts：门禁/安全扫描/privacy-gate/A.5/managed-premerge-evidence）；push 回执（本会话工具输出，未落 evidence）：remote: error: GH006: Protected branch update failed for refs/heads/main. Changes must be made through a pull request. 5 of 5 required status checks are expected；事后 ls-remote origin main 仍为 0af4b0a70（evidence://v1/9896ace81df7f0c93f79257f64ef41189f1b963a7f142d55ad7f855e07476c93）；本地 pre-push 隐私扫描通过（104 文件）。"
tags: [git, push, protected-branch, github, pr-gate, planning]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T22:06:21.340963+08:00"
updated_at: "2026-12-19T22:06:21.340963+08:00"
supersedes: [EXPERIENCE-20261217-首推落后-main-的分支时-git-merge-s-ours-只过锚守卫-不改变审查材料-冻结的是]
---