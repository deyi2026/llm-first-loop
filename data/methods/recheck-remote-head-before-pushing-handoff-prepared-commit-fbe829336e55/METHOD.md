---
method_id: recheck-remote-head-before-pushing-handoff-prepared-commit-fbe829336e55
name: recheck-remote-head-before-pushing-handoff-prepared-commit
description: 续跑/交接任务中，本地已备好待推 commit，交接消息记录了当时的远端头。受理回执或 ls-remote 一旦显示当前远端分支头 ≠ 预期 base，立即暂停计划中的 push：先取远端新提交（作者/parent/files/message），裁决其与本地 commit 是否功能等效。等效 → 弃用本地 commit、复用远端修复、作废未消费的审查资格——对 exactly-one 类 gate（单一 manifest/登记）重复推等效提交会直接打挂门禁；不等效 → rebase 后重走闸。核心：交接消息只是时间快照，共享分支可能已有并发写者接力。
aliases: 远端分支被人先推了, 交接信息是过期快照, 重复提交会打挂门禁, 有人接力把修复推上去了, 推代码前先看远端到哪了
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1767:ce10e577b12611b79b30
evidence_refs: learning:learn:a2cc1edff616
created_at: 2026-11-29T06:03:21.123114+08:00
updated_at: 2026-11-29T06:03:21.123114+08:00
---
## Trigger
交接/续跑消息给出一个本地已备好、parent 指向某远端头的待推 commit，计划对共享分支执行 push；或 push 受理回执中的 push_remote_commit/base_sha 与交接快照记录的远端头不一致。

## Discriminator
当前观察到的远端分支头 ≠ 交接消息记录的远端头（即 ≠ 本地 commit 的 parent）。该事实在当时即可由回执字段或一次 ls-remote 证实，出现即把『直接 push』缩成『先裁决远端新提交与本 commit 的功能关系』这一单一未知量。

## Short path
- 从交接消息提取预期远端头（= 待推 commit 的 parent），明确未知量：远端分支现在是否仍在该头。
- 一次 git ls-remote（或直接读受理回执的 push_remote_commit/base_sha 字段）核对当前远端头。
- 一致 → 按原计划继续 push；不一致 → 停止 push，用 commit 查询取远端新提交的作者/parent/files/message。
- 比对新远端提交与本地 commit 是否功能等效（同 parent、同目的文件簇、同用途）。
- 等效 → 弃用本地 commit、复用远端修复、作废未消费的审查资格；此时再 push 会在 exactly-one 类 gate 下形成重复登记直接打挂门禁。
- 不等效 → 转 rebase/merge 后重走闸链；随后沿原链核 CI/合并态，用户所需事实被权威来源证实即停。

## Stop conditions
- 远端头与交接快照一致：无并发写者介入，直接按原计划 push，不进裁决分支。
- 已确认远端新提交与本地 commit 功能等效且远端链已收口（CI 全绿/已合并/原 base 已为 main 祖先）：弃用本地版，不再以任何形式重复提交。
- 远端新提交与本 commit 不等效且本地修复仍必要：转 rebase/merge 流程，本裁决方法终止。

## Verification
- push 前对 exactly-one 类不变量做计数核对：远端已有同类文件/登记数 +1 后仍满足不变量才推。
- 弃用 push 后，用 PR checks 终态与 merge 祖先关系（compare ahead / merge-base）确认远端修复已通过 gate 并落库。
- 受理回执的 candidate_sha、push_src_commit、push_remote_commit 三值两两核对，任一与交接快照矛盾即触发本方法。

## Counterexamples
- ls-remote 显示远端头仍等于交接快照记录的头：判别事实不成立，直接按原计划执行，不要额外做裁决分支。
- 远端新提交与本 commit 修改不同文件、服务不同目的（他人无关改动）：等效性不成立，应 rebase 保留双方而非弃用本地 commit。
- 目标分支是独占草稿分支、无协调方/他人并发写者：远端漂移先验极低，例行 push 前无需每次做此核对。
