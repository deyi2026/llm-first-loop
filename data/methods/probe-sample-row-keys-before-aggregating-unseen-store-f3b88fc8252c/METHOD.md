---
method_id: probe-sample-row-keys-before-aggregating-unseen-store-f3b88fc8252c
name: probe-sample-row-keys-before-aggregating-unseen-store
description: 对持久化记录库（jsonl 账本/state 文件/台账）做统计、过滤或终态聚合时，若本会话回执从未暴露过该库字段名，第一条聚合命令就是在猜字段结构：猜错的典型症状是 exit 0 却返回全 None/空分组——不算 tool failure、机械摩擦计数器看不见，且撞名同形字段会静默出错账。正确动作是把事后恢复变成第一步：先花一次最小探针（读恰好一行样本打印 keys），把键名与上下文语义对照后，仅用观测到的键名写聚合；所有 state/身份/分组字段逐字来自探针输出，歧义时用一条样本值消歧。
aliases: 先看一行记录有哪些键再统计, 账本字段名别猜先摸底, 统计命令跑出来全是None, jsonl台账字段结构探一眼, 终态计数对不上怎么查
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:4022:cfc2fed3dfeab1273455
evidence_refs: learning:learn:68f451312c75
created_at: 2026-12-09T17:28:53.174359+08:00
updated_at: 2026-12-09T17:28:53.174359+08:00
---
## Trigger
需要通过对一个持久化记录库（jsonl 账本、state 文件、义务/事件台账）写统计、聚合或终态查询来回答状态类问题，而本次会话的回执中从未出现过该库的字段名。

## Discriminator
本会话所有回执与恢复文本只给出散文级语义（如 pass/revise_or_fail、batch/pair 术语），从未打印过库的真实字段名——因此查询里任何字段引用都只是猜测；猜测失败的回执表面正常（退出码 0），只是值为 None。

## Short path
- 定位已在手的库文件，先做最小探针：读恰好一行样本并打印其 keys（未知量：哪些字段承载终态/身份/分组）
- 把探针 keys 与上下文已知语义对照，确定终态字段、候选身份字段（如精确 head/CAS）与分组字段
- 仅用探针观测到的键名写聚合；分组按身份字段而非叙事记忆中的计数
- 若某维度存在撞名候选字段，取一条样本值核对语义后再信任计数
- 得到终态结论后立即进入下一任务动作，不做额外确认轮

## Stop conditions
- 聚合命令引用的每个字段都逐字出现在探针输出的 keys 里
- 状态问题已由终态×身份字段的分组计数回答，且各组计数之和与探针可见总行数自洽

## Verification
- 样本行抽查：该行字段值与所声称语义一致（如 state=pass 的行确为已终态记录）
- 歧义字段已用样本值消歧，不得凭名字相似默认对应
- 计数复核：分组合计等于独立得到的总行数

## Counterexamples
- schema 本会话已暴露过（回执打印过 keys，或本 run 自己创建/写入该库）——直接聚合，再探针就是 post-sufficiency 冗余动作
- 只需子串/存在性检查、不依赖字段语义的一次性检索——猜错也不会误导结论，探针可选
- 行不自描述（定宽二进制、无键值结构的日志）——探 keys 无效，应升级为读声明该库的源码/设计文档
