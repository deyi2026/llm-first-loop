---
title: review_admission(patch) 相对当前 origin/main 取 diff：分支落后 main 时，main 新增代码会被审查员看成「被本分支删除」
scenario: 在 worktree 分支上发起 RULE-AI-28 独立审查（review_admission，scope=patch），期间或之前别的 PR 合入了 main；审查意见指出「移除/改坏了不是我写的代码」。
root_cause: review_admission 冻结的 patch 材料以「当前 origin/main」为 delivery base 计算差异（回执里的 ratchet delivery_base source=refs/remotes/origin/main）。分支基线落后于 main 时，diff = 我的改动 + main 新增代码的反向删除。
solution: 先判定是否为 diff 基线假象（fetch 后对比 merge-base 与 origin/main；再对比分支相对自己基线的 diff），是则变基到当前 main、复跑受影响门禁后重报审查，并把说明写进审查范围内的清单；不是则按真实缺陷修。发起审查前先确认分支未落后 main。
evidence: "2026-11-27 EVO-20261127-dd37be50：首轮 subagent_c97a28ddf3f5 REVISE（P1 指 learning 端点）；当时分支基于 fb6f6b8f7，origin/main 已是 6adcf90bd（PR #142 合入）；`git diff --stat fb6f6b8f7 31074471a -- src/llm_loop/web/routes.py` 仅 +28/−2（全是本改动）。变基到 6adcf90bd 后，subagent_5b250e91e743 / subagent_10aaba8ae57e / subagent_c4fc1a2c4e09 均 PASS。"
tags: [review_admission, RULE-AI-28, diff 基线, 变基, worktree, 假阳性]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T06:09:57.113541+08:00"
updated_at: "2026-11-27T06:09:57.113541+08:00"
---

现象：在 worktree 分支上走 review_admission(kind=full_test, scope=patch)，审查期间别的 PR 合入了 main。审查员给出 P1「本分支移除了 /api/v1/learning/status 的 LearningJournal 相关代码」——而分支里根本没有这些改动。

核实方法：
1. `git fetch origin main`（以主检出为 cwd）后看 `git log --oneline <我的基线>..origin/main`：main 是否前进。
2. `git diff --stat <我的基线> <HEAD> -- <被点名的文件>`：相对自己的基线是否只有自己的改动。
3. 两条都成立 ⇒ 是 diff 基线假象，不是分支缺陷。

处理：`git -C <工作树> rebase origin/main` → 复跑受影响测试与静态棘轮 → 重新发起审查（基线变了即新候选；target 的命令串不变时可挂 previous_child_id 做续审）。把「P1 是基线假象 + 已变基」的说明写进审查范围内的 A.5 清单，续审材料里审查员能看到。

预防：发起审查前先确认 `git merge-base origin/main HEAD` 等于 `origin/main`。

边界：若第 2 步显示分支里确有那些改动，就不是假象，按真实缺陷处理。