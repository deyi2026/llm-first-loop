---
method_id: verify-isolated-reviewer-io-contract-before-dispatch-7e025221cff4
name: verify-isolated-reviewer-io-contract-before-dispatch
description: 向隔离运行的评审/R9 子代理派发任务前，其输入面（能读什么、父会话能否中途注入）与输出面（门禁如何机械判定 PASS）都是当时即可从源码与既有派发回执确定的事实，不先确认就把成本转移到整轮重派：证据不可达→评审方 fail-closed BLOCK（findings=[]）；回执 schema 偏差→实质 PASS 被判 REVISE；事后注入→被隔离守卫拒绝。正确顺序：先直读候选侧读闸模块与门禁判据源码，把证据物化进派发材料或许可读取面内的常规文件，把 verdict/FINGERPRINT 等机械字段逐字钉进简报，再单次派发；守卫拒绝注入即为设计终态，转正式请求而非换姿势重试。
aliases: 审查方收不到证据材料, 隔离子代理无法中途递话, 门禁拒收子代理回执格式, 评审单元卡在跨批接缝核验, 子代理读冻结文件被拒
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:7546:d35565e32d0ca78e4d8f
evidence_refs: learning:learn:d6e9c3b36b56
created_at: 2026-12-08T03:20:31.569126+08:00
updated_at: 2026-12-08T03:20:31.569126+08:00
---
## Trigger
需要派发隔离子代理执行独立审查/R9/准入等门禁评审，任务要求特定证据必须到达评审方，且其回执将被机械门禁判读（schema 校验、指纹校验等）。

## Discriminator
评审方的读闸约束（许可路径形态、大小/数量/时限上限、拒绝模式）与其回执的机械验收 schema 在派发前就是可直读的源码事实（候选树内读闸模块、门禁判据函数、先前 run 的派发回执）；且隔离子代理不存在父→子中途注入通道，守卫拒绝是一次性设计终态。

## Short path
- 派发前列出每个评审单元必须到达的证据项（精确 file:line、测试回执、跨批接缝的两侧内容）。
- 直读候选侧读闸模块源码，确认评审方实际可读的路径形态与硬限制；对照先前派发回执确认材料 schema。
- 把证据物化进派发材料 payload 或读闸许可范围内的常规文件；跨批接缝用嵌入两侧片段预解决，不指望评审方越界读取。
- 从门禁源码取机械验收字段（verdict 行、FINGERPRINT=sha 前 16 hex 等），逐字钉进评审简报/材料。
- 单次派发；若仍需补充信息且被隔离守卫拒绝，立即停止该通道，改走正式请求让下一次派发携带证据。
- 判读回执前先核 schema；schema 偏差的 PASS 按假信号裁决，不据此修候选。

## Stop conditions
- 所有必需证据项已验证落在评审方许可读取面内或已进入材料 payload。
- 首次注入被 review_isolated 类守卫拒绝：停止重试该通道，升级为正式请求。
- 回执机械字段与门禁 schema 核验一致后方可进入裁决。

## Verification
- 评审回执引用了投递的精确证据项（file:line/测试名），而非'证据动作被拒/无法核验接缝'。
- 无 findings=[] 且自述 fail-closed 因证据不可达的 BLOCK 单元。
- 指纹等机械字段与门禁源码 schema 逐字符一致（如指纹=sha 前 16 hex）。

## Counterexamples
- 评审方与父会话同上下文（非隔离）：中途补充信息本就允许且更省，无需预物化。
- 机械盲评场景：答案类内容必须按设计排除在评审读取面外，不得用本方法'送达'。
- 所需证据本来就在冻结 diff/审查范围内：勿重复投递。
- 候选树/门禁源码本地不可读且无先前派发回执：无法派生 schema 时改以 Host 提供模板为准，不猜。
