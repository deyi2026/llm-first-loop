---
method_id: merge-before-batch-review-when-eligibility-sha-binds-head-cb15bf1dc34f
name: merge-before-batch-review-when-eligibility-sha-binds-head
description: 任务同时包含『会推进身份锚定状态的变更』（如在 main 合入修复使 head 前进）与『按该身份发放资格的准入/审查批次』时，先对闸的权威合同（部署版代码/回执）做一次定点直读，确认资格键组成；若资格 sha 含 head/frozen_head、消费端要求 row_sha 全等、放宽条款不适用批记录，则身份每前进一次全部批次资格作废，与装箱是否变化无关。此时先完成变更链冻结最终 head，再对最终 head 一次性跑完整批次审查；禁止在中间 head 上增量补审或按『装箱不变只重审变更批』推进。与恢复场景的 plan 身份分叉卡互补：那卡管已有终态负面结论后的复用裁决，本卡管任务内变更与审查的先后编排。
aliases: 修复合入和送审哪个先做, main 动过之后之前的审查还算数吗, 只改了一小处为什么全部批次要重跑, 闸的资格绑定在哪个提交上, 已 PASS 的批次换了 head 还能用吗, 合并会让在途分批审查白做吗
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:676bf20e-173b-4c50-ba6d-c2ed05374531:2158:5b3446b149154ab60640
evidence_refs: learning:learn:08524f4663e6
created_at: 2026-12-17T22:07:09.273097+08:00
updated_at: 2026-12-17T22:07:09.273097+08:00
---
## Trigger
同一任务既包含会推进某身份锚定状态的操作（如在 main 上合入修复、head 前进），又包含按该身份发放资格的准入/审查批次待跑或部分已完成（回执/检查点把 push 资格记在具名 head 上）。

## Discriminator
资格键组成的合同级事实：闸代码/回执显示批次资格 sha 把 head 与 frozen_head 计入摘要（digest 组成行），联合消费只认 row_sha == row.sha，且 content_fingerprint 放宽不适用批记录 ⇒ 身份每前进一次，全部批次资格作废，与装箱是否变化无关。该事实必须来自对部署版合同的定点直读或具名 head 的资格回执，不能由装箱估算倒推。

## Short path
- 拆解任务两个子目标，识别其中之一会推进审查单元所锚定的身份（head），另一批单元的资格按该身份发放；未知量只有一个：身份前进是否作废批次资格
- 对发出这些资格回执的闸做一次定点读取（digest 组成、消费端等值校验、放宽条款适用范围），一次性回答上述未知量
- 若作废：先走变更链（lane→独审→verify_ref→队列→合并）冻结最终 head，期间不派发任何批次审查
- 对最终 head 一次性跑完整批次审查（含原先已通过的批次），不做基于装箱不变性的增量补审
- 逐张校验资格回执的 sha 与最终 head 一致，全量批次裁决齐即停止

## Stop conditions
- 合同确认资格键只含内容/装箱且放宽条款适用于批记录 → 变更与审查可并行
- 变更被阻断或取消、身份不会前进 → 按当前身份正常审查
- 最终身份下的全量批次均已裁决 → 停止，不做后置补审
- 用户明确要求按当前身份先审并接受重跑成本 → 按指令执行并如实记录代价

## Verification
- 资格键组成以部署版闸代码/资格回执为准，不以装箱估算或记忆中的旧结论为准
- 每张 PASS/REVISE 回执的 row sha 与最终 head 一致（row_sha == row.sha）
- 已裁决批次数等于最终 head 下 plan 的全部批次数，且不存在对被超越中间 head 的增量补审记录

## Counterexamples
- 资格键只含内容指纹且放宽适用于批记录 → 身份前进不作废，可并行审查
- 修复只落在 lane/分支，身份锚定面（如 main head）在审查期间不动 → 当前身份下的审查仍有效
- 审查是纯咨询性质，无下游凭证按 row_sha 消费 → 不存在作废问题，不必序列化
- 变更能否落地尚不确定时，先确认变更确会推进身份再排序；不要为不确定的合并无限期搁置审查
