---
method_id: probe-external-acceptor-contract-before-consuming-route-resources-3a2a42c780bd
name: probe-external-acceptor-contract-before-consuming-route-resources
description: 计划链的最后一步若由本地边界之外的裁决方说了算（远端对目标分支的准入规则、发布平台规则、外部 API 准入），本地闸（钩子/扫描/独审）按构造全过也只构成'远端会接受'的零证据。在消耗稀缺或不可续资源（一次性审查资格、分钟级轮询、工作区搭建）之前，先用只读手段解析外部裁决方的接受契约：按'动作+目标'原话检索经验库，并用平台 API 实测（如 gh api 查目标分支的 protected 与 required checks）。契约结果直接改写路线：受保护→改走分支+PR 流程并预配 PR 侧材料；未保护→按原计划执行。与'从本地源码读闸判定面'的方法互补：闸面清单必须跨过本地边界，把最终接受方也纳入。本回合闸面研究做得很深（钩子 280 行、Host 源码），却全部止步于本地边界，把审查资格消费在必被远端拒绝的直推路线上。
aliases: 推 main 前先查分支保护, 远端会不会让我直接推, 别把独审名额浪费在必被拒的推送上, 本地检查全绿远端还是拒, 这次改动该走 PR 还是能直推
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:30185322-292a-47a4-8486-fb2bb8f4cefe:842:7c2d72ac17b60855ae5a
evidence_refs: learning:learn:dbe28ff3aecb
created_at: 2026-12-19T22:29:17.773343+08:00
updated_at: 2026-12-19T22:29:17.773343+08:00
---
## Trigger
一个多步计划的最终接受/拒绝由本地仓库边界之外的系统裁决（远端对目标分支的准入规则、发布平台规则、外部准入），本地闸预期全部通过，且执行将消耗稀缺/不可续资源（一次性审查资格、长轮询、建工作树/分支）。

## Discriminator
执行前即可廉价获得的两个事实足以把'路线是否可行'从赌博变成可判定：(1) 经验库可按动作检索且已证明存有同仓库 push 过程教训（本回合 search_records 命中全是 git_push 准入机制记录），而'直接 push main 到 origin'这一动作本身从未被检索过；(2) 钩子源码明示上游是受治理的 GitHub 公开仓，其分支准入配置存在只读查询通道。判别问句：'这一步最终由谁接受？它的接受规则我读到过吗？'——本地闸全绿不回答这个问题。

## Short path
- 开题唯一路线关键未知量：'远端/外部裁决方接不接受这条路线'，并写明裁决方是谁
- 一次经验库检索，用动作+目标原话（直接 push origin main、强制 PR、保护分支）取同仓同径记录
- 一次只读平台探测（gh api repos/<owner>/<repo>/branches/main 取 protected 与 required checks），与记忆卡交叉印证
- 按契约分流：protected→改走分支+PR 路线并把 PR 侧前置材料（如提交清单 manifest）排进计划；unprotected→按原计划执行
- 契约确认路线可行后，才建工作区、启动独审、消耗资格；任何一步先于契约解析都视为越序

## Stop conditions
- 接受契约已由只读回执或经验卡确认，且所选路线与契约一致——停止探测，进入执行
- 契约无法只读获取且经验库无同径记录——不盲跑高消耗路线，改用最小可逆试探或先向用户求证

## Verification
- 任何稀缺资格或不可逆动作发生前，能引用一份只读来源（API 回执或经验卡 ref）证明所选路线会被接受
- 若执行后远端仍拒，先核对契约是否还有未满足项（required checks、强制 PR、管理员 enforce），而不是原样重试同一动作

## Counterexamples
- 远端 main 无保护、本仓历史一直直推成功（契约=接受）：直接按原计划执行，探测仪式不加分
- 最终裁决方就在本地（本地钩子/本地审查即终局，无外部系统参与）：走'从其自有源码读闸判定面'的方法即可，本方法的外部探测步骤不适用
- 平台契约不可只读获取且无任何历史教训：不能把'探测不到'当成'会接受'，应先向用户或平台文档求证
