---
method_id: read-remote-admission-from-local-divergence-and-receipts-before-direct-p-69a627ed8325
name: read-remote-admission-from-local-divergence-and-receipts-before-direct-push
description: 在远端写入共享分支（main）前先裁决其远端准入模式：裁决证据已本地镜像——①上游 tracking behind>0 说明远端由另一条路径供血，直推必然 non-FF 被拒；②最近一次受管合并回执的 branch_disposition（『已合并至本地 main。未推送。』）说明既定流程不做直推。两证据排除直推时，连廉价『试探一次』也不要做：拒绝回执不是探索的代价，而是整条被动发现链（开 PR、门禁 manifest、CI 重跑）的入口；本集证据甚至在合并前已被口头复述却未被执行。与『探测外部 acceptor 合同』模式的差别：零外部探测，证据本地且可程序化（解析 tracking 行＋读回执 disposition 字段），且不依赖消耗稀缺资源才触发——一次看似廉价的失败尝试会级联成整套准入机制的被动发现。
aliases: push main 被 GitHub 保护分支拒了怎么办, 远端比本地新还能直接 push 吗, 推送前要不要看合并回执的分支备注, 共享分支走 PR 还是直推, 先查分支保护规则再 push
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:3457:f2e518a82564d642c2f6
evidence_refs: learning:learn:d4a0ca8e949e
created_at: 2026-12-19T22:41:25.222585+08:00
updated_at: 2026-12-19T22:41:25.222585+08:00
---
## Trigger
任务链推进到『把共享分支（main）推送到远端』一步，且本地克隆已持有该分支的 upstream tracking 信息与受管合并回执——即准入模式可在任何远端写入前裁决。

## Discriminator
合并前已可见的两条事实：① tracking 行 main...origin/main [ahead 6, behind 5] → 远端分支含本地直推产生不了的提交，直推必被拒；② 最新合并回执 branch_disposition 明示『已合并至本地 main。未推送。』→ 既定流程从不直推。本集两条证据在合并前均已到手、且被叙述确认（『远端已分叉，push 前要处理』），仍发起直推并吃 GH006 受保护分支拒绝。

## Short path
- 本地链路（签发→入队→合并）落定后，任何远端写入前，先两步读完目标分支 tracking 行（git status -sb）与最近受管合并回执的 branch_disposition。
- behind>0 或回执记『未推送』→ 裁定『远端准入走 PR/发布流水线』，整体跳过直推尝试，不把拒绝当廉价探针。
- 直接走 sanctioned 路线：建命名 release 分支推送（本地 push 闸）、开 PR；开 PR 前按可读来源预置门禁材料——发布推送随附 docs/governance/submissions/ manifest 是本次合并 diff 中已可见的惯例。
- PR 合并/发布受理后，把分叉的本地 main 如实登记为待对账项（不代并对方提交）；拿到部署 deferred_effect 回执即登记 run 后核验并收口。

## Stop conditions
- 准入模式已裁定（behind>0 或回执记未推送）→ 直接走 PR/发布路线，再发起任何直推即违规。
- 证据反而显示直推是常态（tracking up-to-date 且历史存在直推痕迹）→ 无需裁决，直接推送。
- PR 已合并或发布受理、部署 defer 回执在手且 run 后核验已登记 → push/deploy 阶段收口。

## Verification
- PR merge commit 的祖先链包含候选 head sha，合并 commit 号落账到回执/task_state。
- deferred 部署 action id 与 run 后核验项（service_control status=succeeded、各服务 live git_head 等于期望 sha）已登记。
- 收口时本地 main 与 origin/main 的 ahead/behind 计数如实登记，未擅自处理对方提交。

## Counterexamples
- behind=0 且分支历史充满直推痕迹（非受管仓库/个人分支）：直推即正当路径，绕 PR 纯属浪费。
- 上游 ref 长期未 fetch、分叉数可能陈旧：先 fetch 刷新再裁决，不得把陈旧 behind 误读为『远端另有准入路径』。
- 目标是自有一次性分支而非共享受保护分支：无需做准入模式裁决，直接推送。
