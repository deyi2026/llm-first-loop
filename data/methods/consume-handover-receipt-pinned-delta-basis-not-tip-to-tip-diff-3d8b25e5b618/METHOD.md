---
method_id: consume-handover-receipt-pinned-delta-basis-not-tip-to-tip-diff-3d8b25e5b618
name: consume-handover-receipt-pinned-delta-basis-not-tip-to-tip-diff
description: 续跑/移植类任务中，交接状态回执（task_state/交接源事实）已登记对某基线的精确增量结论（基线 SHA、具名文件清单、逐文件 ±行数）时，该结论本身就是权威 diff 基线：第一次取 patch 就直接按回执基线做 merge-base（三点）diff，可限定具名路径，并用回执清单做机械形状核对（文件集合+行数逐项一致）。不要凭直觉重新选基线（如两点 tip-to-tip）：已合过 main 的旧分支做两点 diff 会把整个分叉历史镜像成数百文件噪音，既拿不到目标 patch，又诱导继续排查噪音。形状不匹配=基线选错或回执过期，先重算 merge-base 或向交接源求证。
aliases: 两点diff全是分叉噪音文件, diff结果和交接记录对不上, 三点merge-base还是两点怎么选, 续跑移植先对行数清单, 旧分支合过main后diff爆炸
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:644:6f1cc6e994e11547b6b2
evidence_refs: learning:learn:657e5101ebee
created_at: 2026-12-07T00:14:26.302983+08:00
updated_at: 2026-12-07T00:14:26.302983+08:00
---
## Trigger
需要把另一分支/来源的增量移植到当前树（续跑、收编、对账），且恢复出的交接状态已记录'vs 某基线 N 文件 X+/Y-'级别的增量结论时

## Discriminator
回执在取 patch 之前就已钉死增量的形状（基线 SHA+具名文件清单+逐文件计数）；任何一次 diff 调用的输出形状与之不符（如冒出数百无关文件），判定为 diff 基线选错产生的分叉噪音，而非新证据

## Short path
- 恢复交接状态后，先摘出已登记的 delta 结论：基线 SHA、文件清单、逐文件 ±计数
- 第一次取 patch 就按该基线做三点/merge-base diff，必要时限定到具名路径；不重新用两点 tip-to-tip 推导基线
- 机械形状核对：返回文件集与 ±行数逐项匹配回执清单
- 匹配→按回执移植契约逐文件应用（净零/勿动文件跳过、留原分支的文档不移植）；不匹配→以 mismatch 为线索重算 merge-base 或停止并向交接源求证

## Stop conditions
- patch 已完整取得且形状与回执逐项一致，进入逐文件应用
- 形状核对 mismatch 且重算 merge-base 仍无法复现回执清单→判定回执过期/树漂移，停止移植，先向交接源求证

## Verification
- diff 输出的文件集合与逐文件 ±行数和回执清单一致（含回执标注净零的文件确实无语义变更）
- 消费回执 delta 前确认当前 HEAD 与回执钉住的 HEAD 一致

## Counterexamples
- 无交接回执或回执未记录增量结论：必须自行求 merge-base，本方法不提供基线
- 任务本身问'分支相对 main 的整体分叉/领先落后'：两点 diff 就是问题本身，不应套用回执窄化
- 回执与当前树版本漂移（HEAD 不一致、目标文件已被改写）：回执 delta 不再权威，需重算
- 需对多个上游基线分别取 delta：回执只钉了一个基线，其余仍需独立求取
