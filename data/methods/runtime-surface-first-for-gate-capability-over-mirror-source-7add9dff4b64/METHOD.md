---
method_id: runtime-surface-first-for-gate-capability-over-mirror-source-7add9dff4b64
name: runtime-surface-first-for-gate-capability-over-mirror-source
description: 受管门禁/签发机制上出现源码常量与当前输入相冲（diff 超限、gate SHA 与钉死 pin 不等）时，『运行版到底支持什么/会不会拒』这一未知量归运行面所有：机制自己写入的既往账本行能力字段（batch_kind/batch_index 等）、契约内只读 plan 探询、真实调用回执才是权威证据。镜像主检出 detached/脏且 HEAD≠refs 时源码≠运行版，从它反推产生假阻塞，引发多窗口源码考据、证据库换词重搜、哨兵拒绝与事后翻案。先核检出身份，再用运行面回答，确认后直接走真实入口让门禁自证。
aliases: diff超限是假阻塞还是真要分批, 门禁源码和运行版不一致信哪个, 先调只读plan探针别考据源码, 账本里已有分批记录说明支持, SHA钉死值对不上算不算拦路, 别从镜像检出反推线上行为
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:7178:94acc1209ae6d8d0296c
evidence_refs: learning:learn:e7b83545cc1f
created_at: 2026-12-07T23:00:00.141756+08:00
updated_at: 2026-12-07T23:00:00.141756+08:00
---
## Trigger
本地检出的门禁源码常量/字节钉死值与当前候选输入相冲（如 diff 467,890 > 常量 400,000、候选 gate SHA≠pin），下一步冲动是连续读源码窗口来判断『部署中的运行版是否支持/是否放行』，而不是探询运行面。

## Discriminator
机制自己的运行面当时已能回答该问题：该机制既往账本行已由运行时写入目标能力字段（batch_kind=batch/pair、batch_diff_sha256，本 lane 名下也存在）；工具契约自带只读 plan 动作（明确『不启动 Reviewer、不签发资格』）；且镜像主检出为 detached/脏、HEAD≠refs，源码与运行版不同源。

## Short path
- 把源码常量降级为『疑似约束』而非运行版判决；未知量明确为『运行版行为』
- 先机械核验拟引用检出的身份（HEAD/tree/clean vs refs）；对不上即禁止从它反推运行行为
- 读该机制既往账本行：运行时是否已写入目标能力字段（分批字段在场即证明运行面支持）
- 调用契约内只读 plan 动作取权威义务/风险/测试范围，以此关闭能力疑问
- 直接走真实入口（start/R9），让门禁回执自证（实际返回 6 单元 batch_pair_global、超限 diff 每单元不截断）；仅当运行面缺失或含糊时才源码考据，且先钉死运行版对应提交

## Stop conditions
- 只读 plan 或真实调用回执已权威回答能力/义务/准入问题
- 门禁实际回执（分批 plan、准入 PASS/具名拒绝码）已给出终局裁决
- 用户所需结论已从拥有该事实的权威面取得，无信息重复即停

## Verification
- 实际门禁回执证实能力：Host 对超限 diff 返回 6 单元 batch_pair_global 且每单元不截断
- 每条『运行版如何行为』的源码推断均有至少一个运行面工件（账本行/回执/plan 输出）佐证，无佐证不得写进结论
- 收尾回执不含『据此纠正最初的文件推断』类翻案（本次摩擦的可检测信号）

## Counterexamples
- 镜像检出已核验与部署版逐字节同源（clean、HEAD=refs、tree 一致）——此时源码读是合法廉价预言机，可先于探询使用
- 纯静态/离线门禁：无既往账本行、无只读 plan 动作——源码是唯一证据，必须读，不适用本方法
- 任务本身就是审查候选 diff 内的代码——读候选源码是任务本体，不是反推运行版的摩擦
- 运行面工件已知出自行为已变的旧机制代际且无法确认现行为——不能单独采信，需 plan/真实调用二次确认
