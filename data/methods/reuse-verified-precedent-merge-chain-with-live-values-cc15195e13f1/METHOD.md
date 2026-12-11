---
method_id: reuse-verified-precedent-merge-chain-with-live-values-cc15195e13f1
name: reuse-verified-precedent-merge-chain-with-live-values
description: 当同机同操作已存在一份核对过的受管成功先例（完整链路：入队→confirm 抢槽→合并工作树内 --no-ff 受管合并→done 登记）时，把它当计划骨架逐字执行，而每步参数用当前回执实值替换：expected_version 取本次回执当前版本而非先例字面值，head/base 取本次入队回执，merge_commit 取实际输出，提交消息沿用 base/verify/reviewer 字段模板。不做任何宽发现（不搜 GitHub/外部脚本、不重新推导入口）；只读核验一律绝对 git -C 路径避免 shell cwd 误读；任何真实拒绝（机检 fail、stale、前提被破坏的版本冲突）fail-closed HOLD，不换入口硬试。
aliases: 照上次跑通的那套来, 有现成跑通的路子别再搜, 老例照抄、数字换成这次的, 合并别自创路子照旧例走, 先跑通案例直接复刻执行
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a01b2fac-e88d-4664-9a09-bf7e0c1c9ee1:3279:671b16102b3c7b6ddb94
evidence_refs: learning:learn:ae34a42f5f1c
created_at: 2026-12-03T23:41:04.139623+08:00
updated_at: 2026-12-03T23:41:04.139623+08:00
---
## Trigger
受管合并/队列收口类任务开始时，手上已有一份同机同操作的已验证成功先例（用户给出完整链路，或事件日志中已核对出链路），且首个回执显示当前系统与该链路结构兼容（同一队列语义）。

## Discriminator
动手前已可见：先例链路与当前回执可逐槽对齐——入队回执给出本次 queue_id/head_sha/base_main_sha/version，机检全 pass、entry=ready_for_confirm、stale=false。这把'入口怎么走'的候选空间从任意实现缩成一条已验证链，无需任何外部检索。

## Short path
- 把先例读成参数化骨架（工具→动作→槽位），并明确每个槽位由哪份当前回执供值；不检索外部实现。
- 入队；从回执取本次 queue_id/head/base/version，确认机检全 pass 且 ready_for_confirm。
- confirm 用当前回执版本抢串行槽，不照抄先例字面版本号。
- 绝对 git -C <合并工作树> merge --no-ff <回执head>，消息按 base/verify/reviewer 模板填本次实值。
- done 登记 merge_commit=实际新 main sha，确认 lane 自动收口终态。
- 只读对账：新 main 树==候选树、双亲正确、is-ancestor 均 0、工作树干净、队列空槽空闲，全过即止。

## Stop conditions
- 对账全过且队列 0 项、槽空闲 → 闭环停止，不做多余动作。
- 任何真实拒绝（机检 fail、stale、未授权、前提被破坏的版本冲突）→ HOLD 上报授权方，不换路重试。

## Verification
- 合并输出对账：新 HEAD^{tree} 与候选 head^{tree} 精确一致，双亲=原 main+候选 head。
- done 回执 close_reason=merged、slot 释放、lane 账本自动落 merged 终态。
- 全程只读确认经绝对 git -C 路径执行，结果与队列视图 main 一致。

## Counterexamples
- 回执与先例不再对齐（机检 fail / stale=true / 槽被他人占 / 版本冲突且前提被破坏）：先例失效，走 HOLD 或对应冲突方法（重读前提、基线对齐），不得硬套本卡。
- 操作类别不同：需把新 main 并入 lane 的基线重对齐、引用级快进、登记缺陷重登记等属于其他链路，本卡不适用。
- 没有已验证先例时，本卡不提供发现授权；须先从正式文档/账本/任务书确立入口，再谈执行。
- 先例出自不同机器或不同仓库身份：凭证、路径、队列语义不可迁移，禁止套用。
