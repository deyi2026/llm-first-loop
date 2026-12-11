---
method_id: audit-stale-numeric-claim-by-receipt-and-population-bound-9f98ab2a5b60
name: audit-stale-numeric-claim-by-receipt-and-population-bound
description: 上一 run 写进提交信息/验收标准/交接状态的数字指标（如测试通过数）与本次实测不一致，或将被再次绑定为收尾证据时，不要按假设逐个考古（换选择器？rebase 删了测试？别的冒烟集？）。两步审计定真伪：① 回执检索——找产出该数字的命令回执（命令+退出码+摘要行），miss 即无出处；② 总体计数上界——机械清点该数字声称度量的全部条目（如 tree 内匹配选择器的测试函数总数），若声称值超过上界，则无论选择器范围或历史如何都不可能是真实测量。判定无出处后：不携带旧数字进收尾证据，用一次明确范围的新鲜实测（含退出码回执）替代，并修正已写死的 prose（amend 仅在确认未推送时）。
aliases: 提交信息里的测试数字没有出处, 上轮报的通过数对不上, 旧数字能不能当验收证据, 找不到当初跑出这个数的命令, 验收指标考古, 报的数比能数出来的还多
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:562:d3d8d47b1ab19d492507
evidence_refs: learning:learn:c1ba7ef7dc91
created_at: 2026-11-28T23:50:31.620126+08:00
updated_at: 2026-11-28T23:50:31.620126+08:00
---
## Trigger
先前 run 或本会话早前写进提交信息、验收标准、交接状态等 prose 载体的数字指标（测试数/条目数/覆盖率）与当前实测不一致，或作为验收证据被再次引用而需定真伪

## Discriminator
① 该数字找不到任何对应工具回执（产出它的命令+退出码/evidence ref），且引用它的任务卡 evidence_refs 为空（evidence_required=true）；② 机械清点它声称度量的总体得到的上界低于声称值——满足②更强：一次性排除选择器范围、rebase 历史等一切替代解释，无需逐假设验证

## Short path
- 把未知量收敛为一个：这个数字是哪条命令的哪份回执产出的？
- 做一次合并式回执检索（evidence/archive/records）找产出它的命令回执；miss ⇒ 该数无出处
- 做一次 tree 级机械计数（按选择器匹配的测试函数/条目总数），得到任何命令能报告的上界；声称值超上界 ⇒ 立即判为非真实测量，停止逐假设考古
- 仅当怀疑历史树不同时，补一次 base→head diff 计数封口，之后停止解释来源
- 处置：旧数字不作证据、不携带；用一次明确范围的新鲜实测（退出码+摘要回执）替代；修正已写死的 prose，amend 前先确认远端不含该提交

## Stop conditions
- 拿到替代数字的实测回执（明确范围+退出码+摘要行），且旧数字已从证据链/提交信息中移除或修正
- 回执检索命中且计数上界容纳声称值 ⇒ 旧数字成立，直接采用，无需重测

## Verification
- 修正后的数字必须绑定当次实测回执（命令+退出码+摘要），不得引用任何 prose 或记忆来源
- 实测值应落在计数上界之内（parametrize 等机械差异需可核对解释）
- 改写历史（amend）前用 remote-contains 类检查确认提交未被推送

## Counterexamples
- 数字有当次回执但测量范围不同（旧=全量含 deselect、新=子集目录）：这是范围对齐问题，做一次同范围重测即可，不要判伪
- 回执命中且计数上界容纳声称值（如 parametrize 扩展了条目数）：旧数字成立，直接采用
- 数字不是计数型指标（耗时、哈希、命中率）：总体计数上界法不适用，只能靠回执判定
- 仓库历史不可比（大规模删除/重命名）：base→head diff 计数不可靠，回执是唯一判据
