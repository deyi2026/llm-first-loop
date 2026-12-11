---
title: Agent 沙箱内无法在登记 lane worktree 提交：git index 属共享仓库 .git/worktrees/，被沙箱拒写；普通 Lane 提交须宿主侧执行 scripts/r9_commit.sh
scenario: 在 LFL Agent 沙箱会话里，为登记 lane worktree（.worktrees/<name>）执行普通 Lane 的候选提交：工作树可写，但 git index 位于共享仓库 .git/worktrees/<name>/index，git add 被沙箱拒写（EPERM）。原 task_git_commit 对无 Host Task Lease 的普通 Lane fail-closed。
root_cause: Agent 沙箱可写根=登记 lane worktree 目录本身；worktree 的 gitdir 指向共享仓库 .git/worktrees/<name>/，落在可写根之外，故 index/对象/引用写入一律 EPERM。普通 Lane 又无 Host 签发的 Task Lease，导致 task_git_commit 不可用；含 docs/governance/ 的候选又被 dev 快捷路径按受保护路径拒绝。
solution: "受管路径判定顺序（均有真实回执）：① 沙箱写面——worktree 目录可写，共享仓库 .git/ 与镜像根写入均 EPERM，故 git add/git commit 无法完成（fatal: Unable to create .../.git/worktrees/<name>/index.lock: Operation not permitted）；② 原生 task_git_commit 回执 unauthorized/task_context_not_active（fail-closed，需 Host 为开发会话签发 Task Lease，工具明确要求勿重试）；③ Host dev 快捷路径（scripts/r9_commit.sh --dev + dev_commit_host_authority）对 docs/governance/ 等受保护路径命中 protected_change_requires_full_r9，且需 root 属主审批文件 approvals/dev-commit/<approval_id>.json 与 docs/design/*.md；④ 唯一合规解锁＝属主/宿主在宿主侧、lane worktree 内执行官方全 R9 提交包装：R9_STAGED_ALLOW 设为本次精确路径集 → git add -- <精确路径> → bash scripts/r9_commit.sh \"<fix(r9): ...>\"（rule① 前缀白名单，fix(r9) 不触发 wire-fixtures 回执行要求；该包装自带完整 ci_gate 与 R9 回执，可用 bash scripts/r9_commit.sh --receipt-status <sha> 取回执）。A.5 官方校验器 scripts/check_architecture_submission.py 的 --staged 模式同样依赖可写 index，须在提交产生后改用 --base/--head 复核。沙箱内仍可做且有价值的前置：核对冻结补丁与清单 SHA256、git apply --check/apply、git diff --check、确认改动集恰为声明路径、并用 review_admission(kind=full_test) 在宿主侧对同一候选发起 RULE-AI-28 独立 Reviewer+完整 R9（scope=patch+paths 冻结真实候选）。"
evidence: "本轮真实回执：git add → fatal: Unable to create '~/Project/llm-first-loop-mirror/.git/worktrees/event-wake-authority-20261203/index.lock': Operation not permitted；实测 touch 同目录与镜像根均 EPERM、worktree 目录可写；task_git_commit → unauthorized / task_context_not_active；dev_commit_host_authority.py 中 DENIED_PREFIXES 含 docs/governance/ 且 require(...,'protected_change_requires_full_r9')，approvals/dev-commit/ 需 root 属主审批文件；r9_commit.sh 常规模式执行完整 ci_gate 并归档 R9 回执（r9_receipts/<candidate>）。"
tags: [lane, git-commit, sandbox, r9, a5, task-lease, hold]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-03T03:38:00.162612+08:00"
updated_at: "2026-12-03T03:38:00.162612+08:00"
---