---
method_id: pin-live-contract-shas-and-supersede-notice-on-baseline-drift-85308fca0a91
name: pin-live-contract-shas-and-supersede-notice-on-baseline-drift
description: 适配交付物所依赖、由另一会话在活动共享组合树上独家演进的契约（schema/端点/fixture）时，读到的只是某时刻快照而非契约终态。读契约同批固定关键文件 blob SHA 并显式绑定；发协调通知前重读核对；未漂移则在通知中绑定 SHA 并声明基线时效；已漂移则 diff 增量、重适配、发更正件作废旧通知 id。指派中『唯一组合写者/最终 fixture 在对方』的字样就是启动该流程的判别信号；快照缺失只能表述为『所绑快照未含』，不得断言契约不提供。
aliases: 别人还在改的接口怎么适配, 发完协调消息后契约又变了, schema被对方更新后重新适配, 交付前核对契约文件哈希, 更正通知作废先前通知
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:2182:a30e967841c03dc4d180
evidence_refs: learning:learn:d7592be21882
created_at: 2026-12-05T19:35:34.451463+08:00
updated_at: 2026-12-05T19:35:34.451463+08:00
---
## Trigger
我的交付物（适配代码/测试/协调通知）依赖另一个具名会话拥有并持续写入的活动共享树契约（schema/端点/fixture），且指派文书中明示该会话为唯一写者或最终契约/fixture 来源。

## Discriminator
两个当时已可见的事实：①任务指派已点名唯一写者与最终 fixture 归属对方——契约新鲜度从一开始就是显式未知量，不能把一次快照读当契约终态；②工具回执自带关键契约文件的 blob SHA 与共享树脏计数，重读一次即可机械判定快照是否仍有效（本集 dirty 118→124、schemas 哈希变化即被回执捕获）。

## Short path
- 从权威树读契约的同一批命令里记录关键契约文件的 blob SHA（routes/schemas 等），把适配显式绑定到该快照
- 适配代码与测试：断言只引用快照内事实；快照里没有的表述为『所绑快照未含』，不写成『契约不提供』
- 发协调通知前用一次定点命令重读/重hash这些契约文件并比对脏计数
- 未漂移：通知显式绑定 SHA 并注明基线以写者当前树为准；已漂移：diff 增量字段（如新增必填声明层）、重适配、发更正件作废旧通知 id
- 基线再次前移则重复第 3-4 步，每次只做定点 diff，不重新全局发现契约

## Stop conditions
- 通知绑定的 SHA 与发送时刻复核结果一致，且唯一写者已确认或最终 fixture 已到手
- 确认契约来源已冻结/版本化、无活动写者，转为普通一次性适配，不再设复核循环

## Verification
- 更正/最终通知中列出的契约文件 SHA 与发送时刻的重读回执逐字一致
- 若存在先前通知，新件显式引用并作废其 id，任意时刻只有一条有效契约声明在流通
- 对『快照里没有的字段』的表述限定在所绑快照版本，而非断言端点永不提供该事实

## Counterexamples
- 契约来自冻结的发布版本或只读快照，不存在活动写者——pin 一次即可交付，复核循环是纯开销
- 我自己就是该共享树的唯一写者，外部漂移源不存在
- 契约文件不带 SHA/version 等完整性元数据，无法机械比对——此时以定点全量重读 diff 为准，不做伪绑定
- 一次性只读查询、不发任何交付/协调通知的任务，无『通知作废』问题，方法不适用
