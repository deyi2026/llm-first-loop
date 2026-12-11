---
method_id: resolve-credential-session-locality-before-delegating-gated-execution-b6d13493a305
name: resolve-credential-session-locality-before-delegating-gated-execution
description: 父会话已持有覆盖精确产物与执行面的 PASS 资格回执（consumable_scope 明示 authorizes/scope/revalidated_on_use）时，把闸门依赖的执行委托给会话隔离的子代理，子代理既看不到该回执、白名单又无检索/派生工具，只能从零自赚准入，常在闸前被终态拒绝（如产物已全推送且树干净、delta 为空的按设计拒绝），整段子代理轨迹作废，父会话还要白等轮询。正确动作：spawn 前先解决资格的会话属地——闸门步骤改在持凭据会话内分步真实执行，或显式把资格派生/转移写进子代理任务书后再委托；绝不假设子会话能继承或顺利重赚资格。
aliases: 子代理看不到主会话的审查回执, 资格应该在哪个会话消费, spawn子代理前先想凭据怎么带过去, 跨会话复用PASS资格别重复赚准入, 闸门委托前先定谁拿回执
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:7675:c98400f8929d4b4c144c
evidence_refs: learning:learn:6d030f36a334
created_at: 2026-11-28T22:05:49.991675+08:00
updated_at: 2026-11-28T22:05:49.991675+08:00
---
## Trigger
父会话刚收到 PASS 资格回执且其 consumable_scope 覆盖当前候选产物与拟执行动作，正要 spawn 一个工具白名单隔离的子代理去执行该闸门依赖的操作，而子代理的第一步将是自行申请准入。

## Discriminator
回执字段明示资格只存在于父会话：qualification=PASS、consumable_scope.scope=tree、authorizes 覆盖目标执行面、revalidated_on_use=整树内容摘要；同时 spawn 回执的 tool_scope 白名单不含任何回执检索或资格派生工具，子会话结构上无法继承或复用该资格。

## Short path
- 收到 PASS 回执先读 consumable_scope：覆盖哪个产物摘要、授权哪些动作、如何复验——未知量是『这张回执到底授权什么』
- 规划闸门执行时先定执行者属地：持凭据会话内执行 vs 委托子代理——未知量是『谁能消费这张回执』
- 若子代理白名单无法检索/派生资格，闸门步骤改在父会话内以后台 job 分步真实执行，每步取真实退出码
- 若确需委托，spawn 前把资格派生/转移显式写入子代理任务书（如凭覆盖 PASS 派生一次性复跑资格）
- 闸门链条全部真实执行完毕即停，不为同一候选 SHA 重复启动资格赚取运行

## Stop conditions
- 闸门各步骤已在持凭据会话内真实执行并取得真实退出码，且覆盖回执的内容摘要与当前产物一致
- 或子代理 spawn 前资格已显式转移/派生进其任务书，委托链成立

## Verification
- 实际执行会话确实持有并可消费该覆盖回执（scope 与内容摘要匹配当前产物）
- 未为同一候选 SHA 重复启动资格赚取运行；子代理未被预置于结构性注定被闸拒绝的位置
- 各步骤退出码来自真实执行回执，未被管道掩蔽

## Counterexamples
- 无任何覆盖资格在档的全新产物：子代理自赚准入是正路，本方法不适用
- 子代理白名单含回执检索/派生工具且任务书已写明凭据来源引用，可继承时直接委托即可
- 父会话回执 scope 与子代理产物不匹配（如 patch vs tree、不同候选 SHA），不覆盖其工作，子代理必须自行取资格
