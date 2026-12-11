---
title: "top-dirty staged revert governance: evidence-first triple-check then precise restore (20261209)"
scenario: 多代理共享主树顶层 detached HEAD 上并存：staged 状态实为某已合入 main 提交的精确 revert（无任何 lane/goal/事件登记、提交会破坏现网演进），unstaged 为有 evolution 登记但从未 commit 的有效增量（main 未吸收、无冲突移植路径）。需要在不阻断并行 lane 交付、不动知识提交与 main 的约束下治理。
root_cause: git index/worktree 状态不记录操作者与时间；治理必须靠内容同一边一切换为机械比对，身份归因（谁 staged 的）在事件流无记录时明示不可确证，不以时间重叠指控作者
solution: 五步法：保全→机械裁决→三条件闸→精确路径 restore→后置验证。详见 body。
evidence: 2026-12-09 会话回执链：.releases/evidence/governance-top-dirty-20261209-1321/ manifest 01~82；清理后 porcelain 恰剩 3 个 .M、p6_match_HEAD_diff_exit=0、worktrees_diff_exit=0、HEAD=0d52015d8/main=7b8e32c71 未动；EVO-20261126-3215b169 六特征串在 main 三文件全部 NOT_FOUND（60-evo-features-in-main.txt）
tags: [git-governance, shared-worktree, staged-revert, top-dirty, evidence-first, 20261209]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-09T13:35:39.682237+08:00"
updated_at: "2026-12-09T13:35:39.682237+08:00"
---

共享主树顶层（detached HEAD）上 staged revert 与 unstaged 有效增量并存的治理流程：
① 只读保全先行：staged/unstaged patch、三方 blob（index/HEAD/worktree）、manifest sha256 落独立 ignored 目录。
② 机械裁决不用文件名重叠判语义：staged 是否纯反向用「diff staged_patch reverse(commit→commit^)」逐字节比对（exit=0 即纯 revert）；unstaged 是否已被 main 吸收用特征串 `git grep <feature> main -- <file>`（实现函数名等 6 特征全 NOT_FOUND 即未吸收）。
③ 清理三条件（缺一不清）：lsof 零在途写句柄+无 goal/lane/事件登记该操作；保全完整可还原；确属无效遗留（如 revert 已合入 main 且仍在演进的功能=提交必破坏现网）。
④ restore 前置校验：重 dump `git ls-files -s` 与保全时 diff，非零中止（防并行改动窗口）。
⑤ restore --staged --worktree 用精确路径列表，禁止 blanket；后置验证 HEAD/main rev-parse 不变、worktree list diff exit=0、porcelain 恰剩预期条目。
反例边界：未吸收的有效增量若相对 main 差异巨大（如 -773/+380），无无冲突移植路径，且原属主会话/lane 已终态不可寻址时——不清理不转移，列 Owner 裁决项，防止治理滑入未授权开发。