---
method_id: prove-review-reblock-by-plan-identity-withhold-dispatch-escalate-config-a8c8798f279e
name: prove-review-reblock-by-plan-identity-withhold-dispatch-escalate-config
description: 独立审查派发前，若既有同族审查单元已因『轮次预算耗尽』fail-closed BLOCK（缺陷计数全零、findings 空），且新单元的 planner 输入与旧失败逐字节恒等（登记路径集合/batch_paths_sha256 相同）、可信 Reviewer 配置未变，则用运行版 planner 复算即可证明派发必然重演旧 BLOCK，不应原样派发；正确动作是：从可信配置面（受管 env/provider registry/模型目录/收据）取窗口与 chars_per_token，产出改预算的最小配置差分并附 fail-closed 验证方案交 Owner 批准，同时与该预检无关的独立验证（如全量 R9）按既有授权并行推进。区别于派发后的 BLOCK 补救：本方法在派发前用恒等推演代替『再堵一次才知道』。
aliases: 预检发现独审必超预算还要派吗, 审查会重演旧BLOCK吗, 同路径同配置重算reviewer轮次, 轮次预算耗尽别急着重派, 先提chars_per_token审批再派审
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:8098:940db928e1aac172bcce
evidence_refs: learning:learn:ad6f455ae457
created_at: 2026-12-08T13:01:49.380108+08:00
updated_at: 2026-12-08T13:01:49.380108+08:00
---
## Trigger
需要对新 head 派发独立审查，而同 lane 前一版审查单元已以『轮次预算耗尽』BLOCK 收场（p0=p1=0、findings=[]、gaps 只点名未核事实），且任务边界明确『容量先预检再派发/不盲目重复原预算大材料审查』。

## Discriminator
派发前即可核得两条事实：① 新 plan 与旧 BLOCK 单元的登记路径集合逐字节恒等（batch_paths_sha256 一致）；② 可信 Reviewer 配置（模型、context、chars_per_token）自旧 BLOCK 后未变。二者同时成立 ⇒ 运行版 planner 的 wrapper/ceiling/wire/rounds 必全同 ⇒ 派发是确定性重演，无需实测即可预证。

## Short path
- 从可信面取 Reviewer 与预算事实：受管 dotenv/provider registry/模型目录/最近审查收据，不采信模型自述预算
- 从旧账本与回执取旧 BLOCK 单元的 rounds、paths_sha256 与 closure_basis
- 用运行版 planner 出新 plan，逐字节比对 paths_sha256，并按其自身公式复算 rounds
- 恒等且 rounds ≤ 旧 BLOCK 轮次 ⇒ 不派发，产出最小配置差分（如 chars_per_token）加逐项 fail-closed 验证方案，升 Owner 审批
- 与该预检无关的独立验证（全量测试等）按既有授权并行推进，不互相阻塞

## Stop conditions
- paths_sha256 或 Reviewer 配置任一发生变化 ⇒ 恒等推演失效，重新复算后可照常派发
- 旧 BLOCK 带实质 findings（真裁决失败）⇒ 预算推演不适用，走缺陷修复路径
- 无审批通道且派发为硬性义务 ⇒ 如实记录预测重演，仍按正式入口派发

## Verification
- 用本材料实测 chars/prompt_tokens ≥ 新配置比值（确认新比值仍保守）
- 配置热载后实测 live 预算与预期一致
- 新 plan 的 unit_rounds 与 paths_sha256 与预测逐字节一致
- 首单元 rounds 超过旧值且无 reviewer_unavailable/静默截断（fail-closed 可见）
- 篡改批/缺批负例仍被门禁拒绝（fail-closed、独立审查、SHA 绑定等控制不变量未削弱）

## Counterexamples
- 候选修复引入新文件使登记路径集合变化 ⇒ plan 输入已变，rounds 可能不同，必须真实复算而非引用旧结论
- Reviewer 模型/窗口/chars_per_token 自旧 BLOCK 后已变更 ⇒ live 预算需重算，不能沿用旧 rounds
- 旧 BLOCK 有实质缺陷 findings ⇒ 是真裁决失败而非预算问题，本方法不适用
- 首轮审查、无同族预算耗尽先例 ⇒ 缺少恒等基线，本方法不适用
