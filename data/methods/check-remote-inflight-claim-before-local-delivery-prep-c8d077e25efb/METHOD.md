---
method_id: check-remote-inflight-claim-before-local-delivery-prep-c8d077e25efb
name: check-remote-inflight-claim-before-local-delivery-prep
description: 『继续完成』类续跑且目标为把本地 delta 送达共享远端（push/PR/merge）时，若当时可见证据显示并发交付者存在（回执列出的他人 live lane、远端由 PR 供血的 merge commit、同模式 head 分支名），第一个未知量不是『如何让这批内容过门禁』，而是『这批内容是否已被在途 PR 认领』。先 fetch + 一次定点 open PR 查询做重叠裁决：重叠→不建平行 PR，把本地审查发现转交 owner；不重叠→才投入分支/rebase/清单/独审，且在开 PR 与 push 门点前重核（远端在会话期间持续前进）。区别于『直推 vs PR 准入模式』裁决：本卡裁决的是 PR 归属与重复认领。
aliases: 别人已经开了 PR 还要不要再建, 多会话同时往 main 送货别撞车, 这批提交是不是已有人在途认领, 开 PR 前先看 open PR 列表, 续跑先和远端对表
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:30185322-292a-47a4-8486-fb2bb8f4cefe:946:129b03246e3e195fde09
evidence_refs: learning:learn:df5904ae538c
created_at: 2026-12-19T23:35:14.054678+08:00
updated_at: 2026-12-19T23:35:14.054678+08:00
---
## Trigger
极简续跑指令（如『继续完成』）且目标是把本地 main delta 送达共享远端（push/PR/merge）；当时回执/记忆已显示并发交付者存在——他人 live lane 清单、保护分支 PR 供血惯例、近期 merge commit 的 head 分支与本会话拟建分支同模式。

## Discriminator
动手准备前当时已可见的三件事实：①lane_main_write_conflict 回执明确列出他人 live lane（并发会话存在是权威事实而非猜测）；②该仓库 main 为保护分支、交付走 PR+required checks（经验卡与 origin/main 的 PR merge commit 均可见）；③已上线 PR 的 head 分支名与本会话拟建分支同模式，说明同模式分支正从别处供血。三者共同把『为整批内容做交付准备』缩成『先一次 open PR 定点查询，判断这批内容是否已被认领』。

## Short path
- 用 git delta 回执确定待送达提交集合（origin/main...HEAD），先不投入任何门禁准备劳动
- fetch origin + 一次定点 open PR 查询（gh pr list，必要时 gh pr view <n>）；未知量=这批内容是否已被在途 PR 认领
- 对每个 open PR 用 head 分支名模式 + commit 集合/diff 与本地 delta 做重叠裁决
- 重叠→不建平行 PR、不重复准备；把本地独审发现（分级问题清单与报告路径）转交在途 PR owner 并留回执 id
- 不重叠→才进入分支/rebase/清单/独审；在开 PR 与 push 每个门点前重核 open PR 面（远端是移动权威面，run 期间会前进）
- 一切写远端动作停在用户确认点，不得以本地准备完成为由自行 push/merge

## Stop conditions
- 在途 PR 已覆盖本地 delta 且 owner 已被通知（有回执 id）→ 停止交付准备，转交收口
- 确认无重叠、本地验证与独审完成 → 停在用户确认点等待合并授权
- 门点重核发现远端前进或新增认领 → 重做重叠裁决后再动

## Verification
- 『再建一个 PR 就是重复』这类裁决必须引用 gh pr list/view 回执（PR 号、head sha、分支名），不得凭分支名相似推测终局
- 转交 owner 的通知及其内容（审查发现、报告路径）须有可查回执
- 最终状态断言（没推/没建 PR/没合并）与 git ref 及 GitHub 实际状态复核一致

## Counterexamples
- 单人独占仓库、无并发 lane/PR 迹象：直接走交付准备，先查认领面是纯开销
- open PR 与本地 delta 内容不重叠（目标不同）：走自己的交付路径，重叠裁决落到『不重叠』分支即可
- 查询时点恰在对方 PR 开出前的竞态窗口：单次查询无法消除竞态，价值在门点重核；但竞态存在不构成跳过核验的理由
