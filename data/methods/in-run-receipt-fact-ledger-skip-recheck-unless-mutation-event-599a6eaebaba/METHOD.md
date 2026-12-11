---
method_id: in-run-receipt-fact-ledger-skip-recheck-unless-mutation-event-599a6eaebaba
name: in-run-receipt-fact-ledger-skip-recheck-unless-mutation-event
description: 同一会话内，回执已对钉死对象身份（同 SHA/lane/plan/计数键）打印过的事实（祖先关系、delta 计数、队列与消息列表计数、门禁结论）是持有事实，记入 run 内账本；需要该事实时先查账本：无在途突变事件则直接引用，不重发同义命令。新未知量的脚本可把持有事实的复核作为廉价副产品并入，但不派发独立复查动作；等待特定回复靠全局计数不变+目标 ID 缺席判定，不原样重读全量枚举。本集该摩擦表现为：同一 (candidate head × main) 下的非祖先/delta=122 被重复计算三次，180/18 的全量消息列表被原样重读一次。
aliases: 同一条只读核查跑了两遍, 上次结果已经有了又查一遍, 等回复期间反复翻消息列表, 重复验证没变化的东西, 省掉零信息的重复调用
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:4232:191bc31808316882c0a3
evidence_refs: learning:learn:08b304ab0e23
created_at: 2026-12-06T14:19:21.789212+08:00
updated_at: 2026-12-06T14:19:21.789212+08:00
---
## Trigger
准备发出读取/核查类命令或重读某全量枚举时，其要回答的未知量在本 run 早前回执中已对同一钉死对象（同候选 head、同 main SHA、同分支/计数键）打印过答案。

## Discriminator
合取判别：①早前回执已对相同对象身份打印过同一事实（祖先关系/delta 计数/全局 pending 计数）；②两次采集之间不存在可变更该对象的在途或已发生事件。②不成立（回执标 status=merging、restart_required、他人 live lane 指向同一对象）→ 强制重查；②成立 → 该重发是零信息动作，直接引用持有值。

## Short path
- 收到回执时，把其中钉死对象身份的事实连同来源回执记入 run 内持有账本
- 下一步需要某事实时先查账本：命中且无在途突变事件 → 直接引用，不发命令
- 账本未命中，或存在在途/已发生突变事件 → 重新采集一次并更新账本
- 处理新未知量时，持有事实的复核只并入同一脚本作副产品，不派独立复查命令
- 等待特定回复/事件：核对全局计数是否变化及目标 ID 是否出现，而非重读全量枚举

## Stop conditions
- 裁决所需的全部事实均持有带来源的值，且相关对象无在途突变 → 停止发现，进入行动
- 枚举来源的全局计数与上次一致且目标 ID 缺席 → 判定无新事件，停止该来源轮询

## Verification
- 报告/裁决引用的每个事实可指出来源回执与对象身份；持有后对象可能被变更的，在用作行动输入前重采集一次（如对齐前的 main SHA、merge-tree 预检、CAS version）
- 每条被跳过的复查：其对象身份参数与早前回执逐字段相同，且两次采集间无可变更该对象的事件记录

## Counterexamples
- 对象正在被变更或刚被变更（如 slot status=merging 期间 main 从旧值落为新值）→ 必须重查；本集在合并落地前后重查 main 正是正确且必要的
- 事实将作为写操作的门槛输入（merge-tree、CAS version、审批/门禁前提）→ 使用前必须新鲜采集，不得用持有值
- 早前值来自跨 run 的持久 plan/spec/状态文件而非本 run 回执 → 属『记录基线须对活值重验』场景，不适用本方法
- 上次采集本身是有界/部分覆盖（source_partial、总长未知）→ 不得以计数不变推断无新事件
