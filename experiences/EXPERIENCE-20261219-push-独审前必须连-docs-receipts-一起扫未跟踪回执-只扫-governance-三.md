---
title: push 独审前必须连 docs/receipts 一起扫未跟踪回执——只扫 governance 三目录会白烧一次审查资格
scenario: 在 LFL 仓库（自定义 hooksPath=.githooks、push 需 review_admission 独审）对 main 发起 git push：先跑 review_admission(kind=git_push) 拿到 PASS，再执行 push。
root_cause: 把「回执目录」等同于治理回执三目录（docs/governance/receipts、docs/governance/review-receipts、docs/verification），漏掉 RULE-AI-28 自 2026-11-10 起的回执落点 docs/receipts/；同时未先读 .githooks/pre-push 的实际扫描范围就发起审查。
solution: 发起 review_admission(kind=git_push) 之前，先按仓库实际钩子核对三件事：①`git config --get core.hooksPath` 并读 .githooks/pre-push 全文，列出它扫描的目录与 fail-closed 条件；②`git ls-files --others --exclude-standard -- docs/receipts docs/governance/receipts docs/governance/review-receipts docs/verification`（未跟踪回执，含 docs/receipts 这个 2026-11-10 后的回执落点）必须为空；③`git grep -n 待回填 <ref> -- <同样的回执目录>` 无命中。任一不满足就先解决（入库/协调/换干净 worktree），不要先烧审查资格。
evidence: "2026-12-19 push 尝试回执：git push origin main 退出码 1，stderr 逐条 \"[pre-push] 拒绝：回执 docs/receipts/20261219-daily182-public-verified.json 未入库（未跟踪）\"（daily176–daily182 共 17 个 *.json）；钩子源码 .githooks/pre-push:129-143 注释「新落点未入库闸（2026-11-10）：docs/receipts/ 的回执未跟踪即拒推，fail-closed」；`git ls-files --others --exclude-standard -- docs/receipts | grep -c '\.json$'` = 17；`git ls-remote origin refs/heads/main` 仍为 0af4b0a70（未推送）。前置误判证据：我在 review_admission(start) 前只扫了 docs/governance/receipts、docs/governance/review-receipts、docs/verification 三个目录（回执为空），漏掉 docs/receipts。"
tags: [git-push, pre-push-hook, review-admission, receipts, fail-closed, governance]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T21:31:31.315582+08:00"
updated_at: "2026-12-19T21:31:31.315582+08:00"
---