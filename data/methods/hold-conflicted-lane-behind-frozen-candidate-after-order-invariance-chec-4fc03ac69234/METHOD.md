---
method_id: hold-conflicted-lane-behind-frozen-candidate-after-order-invariance-chec-4fc03ac69234
name: hold-conflicted-lane-behind-frozen-candidate-after-order-invariance-check
description: 交付协调中被问『冲突路径先行交付还是挂起』时，先用两个当时可见事实判顺序是否影响总成本：①在手凭证回执绑定候选head与base_main；②base_main..当前main的漂移面覆盖凭证声明的审查锚点/闸门文件。两者成立⇒任何一方先合入都须并入新main并重跑独审+全量门禁，重验成本与交付顺序无关；顺序的唯一作用是决定冲突解决负担落在谁头上。冻结候选固定base、重新冻结昂贵，本lane可随时rebase⇒把冲突派给廉价适应方：自己挂起，等对方按其冻结base先合入，以新main指针为解除触发，解除后走完整正式流程。若凭证不绑base或漂移不触及冲突面，顺序可能真省成本，本卡不适用。
aliases: 撞文件了该谁先合并, 旧审查凭证换基线还能复用吗, 对面冻结了我先交会不会坑它, 等新主干合完再rebase行不行, 交付顺序谁让谁
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a01b2fac-e88d-4664-9a09-bf7e0c1c9ee1:2979:300205419e50771f1173
evidence_refs: learning:learn:0ebab4ce24cb
created_at: 2026-11-30T13:27:58.420070+08:00
updated_at: 2026-11-30T13:27:58.420070+08:00
---
## Trigger
交付协调请求要求裁决：本lane与外部已冻结候选存在唯一冲突路径，问该路径按正式流程先行交付还是挂起；本lane在手的审查/门禁凭证绑定(候选head, base_main)，且约束为仅协调（不开发、不重审、不部署）

## Discriminator
两个当时可见事实的合取：①凭证回执显式绑定 candidate_head 与 base_main（含审查kind与声明路径）；②base_main..origin/main 的有界漂移检查（diffstat/改名）覆盖凭证声明的审查锚点或闸门文件。合取成立即判定：无论谁先交付都必须并入新main并重跑独审+全量门禁，重验成本与顺序无关，顺序仅决定冲突解决负担的归属

## Short path
- 读在手凭证回执的绑定字段（候选head、base_main、审查kind、声明路径）——未知量：旧凭证对什么有效
- 一次有界检查 base_main..当前main 的 diffstat/改名与冲突文件在两侧的增量——未知量：main 漂移是否触及凭证范围与冲突面
- 漂移触及⇒判定重验成本与交付顺序无关；未触及⇒退出本卡逐项另算
- 比较双方适应成本（冻结候选重冻结/解冲突 vs 本lane随时rebase），把冲突解决负担派给可廉价适应的一方
- 输出裁决+协调顺序：挂起方写明精确解除触发（对方合入后的新main指针）与解除后完整动作链（merge→解冲突→重审→门禁→准入→PR→合并审查）

## Stop conditions
- 已产出每项事实有工具回执支撑的交付/挂起裁决与可执行协调顺序，且仅协调约束已声明遵守，即收口
- 发现凭证不绑定基线、或基线..main漂移不触及冲突面——顺序可能真影响总成本，转入逐项成本比较而非套用本卡

## Verification
- 裁决引用的每条硬事实可指认到工具回执：祖先检测退出码、diffstat计数、凭证绑定字段值、账本状态行
- 挂起理由能压缩为两条各自独立成立的事实：省不掉的重验成本 ＋ 冲突负担转移方向

## Counterexamples
- 凭证不绑定基线（只绑内容摘要或标记复验不受基线影响）且main漂移不触及声明路径——先交付可能真省一方成本，不应套用
- 冲突对面同样是可廉价rebase的普通lane而非冻结候选——双方适应成本对称，按队列/优先级规则定序而非本卡
- 本lane凭证绑定的基线恰等于当前main、无漂移——无重验成本，直接按正式流程交付即可
- 交付顺序由外部统筹方明示决定、本run无裁决权——只回报事实与证据，不代为裁决
