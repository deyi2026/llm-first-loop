---
method_id: resolve-candidate-sha-identity-from-host-repo-before-lane-and-gate-write-70bac38b00f4
name: resolve-candidate-sha-identity-from-host-repo-before-lane-and-gate-writes
description: 门禁交付链中 lane 与各闸的载荷携带身份字段：宿主 repo 路径、分支名、base/head SHA。当候选提交由先前会话或旧 lane 产出时，继承来的名字常已过期（分支已改名、制品已在 clone/worktree 间搬移、独立 clone 冒充 linked worktree）。这类契约写入只能填从目标 SHA 宿主上直接观察到的值：一条只读探测定出（宿主路径、实际分支、HEAD、clone/worktree 形态）四元组，lane 一次登记到位。绑定失配类拒绝（repo/branch 对不上、源提交不可解析）不是改措辞重试的信号，而是点名某继承字段已过期的观察指令：只对该维度重新观察，用观察值单次重发，不要沿用假设值反复受理或重复开 lane 迁移。
aliases: lane注册分支名与实际不符被拒, push闸认不出候选提交在哪个分支, 候选SHA在哪个worktree先查再登记, 旧lane继承的分支名过期了, 闸门报分支对不上先重新观察再重发
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9199:7324de6cc23f8a9e3cea
evidence_refs: learning:learn:8aacf8b80270
created_at: 2026-11-29T18:53:53.272963+08:00
updated_at: 2026-11-29T18:53:53.272963+08:00
---
## Trigger
任务点名一个隔离候选 commit SHA 走门禁交付链（审查→push→合并→CI），而分支与宿主绑定继承自旧 lane、目录命名惯例或交接记忆，并非本次观察所得；环境中同时存在多个 clone/worktree。

## Discriminator
目标 SHA 的宿主可用一条只读命令确认，其真实分支与形态（linked worktree 还是独立 clone）在同一宿主上可确定性读出；且此前已有一张绑定失配类拒绝回执点名失配维度，证明假设值与工件实际不符。

## Short path
- 先确认宿主：用 worktree list 或对候选路径验 HEAD，找到 HEAD 等于目标 SHA 的 clone/worktree，并判明它是独立 clone 还是真 linked worktree
- 在该宿主一次读出实际分支（rev-parse --abbrev-ref HEAD）、完整 HEAD 与 remote，得到可引用的身份四元组
- 用观察到的四元组一次性登记 lane 并原文受理各闸；不按假设名先登错再迁移重开
- 若仍收到绑定失配类拒绝：只对被点名维度重跑第1-2步观察，用新观察值重发一次；两次仍失配即停下核对任务约束

## Stop conditions
- 闸门以观察四元组受理成功，后续链路沿用同一绑定
- 观察显示该 SHA 位于多条分支且任务约束不能消歧 → 停下问人，不猜
- 任何宿主都找不到该 SHA → 上报缺口，不虚构绑定继续走链

## Verification
- 在确认宿主上重跑 rev-parse，分支与 HEAD 和 lane、各闸载荷逐字一致
- 受理与 push 回执不再含绑定失配类拒绝；远端新 ref 名与观察分支相同

## Counterexamples
- 任务文本已逐字给出分支与 repo 且闸门照单接受 → 原文使用，不重新推导
- 分支/worktree 是本 run 自己刚创建的，创建回执即权威观察 → 无需再核一遍
- 拒绝类型是缺字段或权限类 → 分别走补字段、授权流程，与绑定失配无关
- SHA 已被合并、可从多条分支到达，观察返回集合而非单值 → 需 owner 或任务约束裁决，不能自动挑一条
