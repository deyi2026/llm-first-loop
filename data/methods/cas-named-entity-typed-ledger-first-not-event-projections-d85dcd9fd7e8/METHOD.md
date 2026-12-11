---
method_id: cas-named-entity-typed-ledger-first-not-event-projections-d85dcd9fd7e8
name: cas-named-entity-typed-ledger-first-not-event-projections
description: 对带 expected_version CAS 合同的具名受管实体（lane 等）做受管更新时，全量替换型入参（如 paths 完整列表）必须取自该子系统自身的类型账本——受管审计目录下按实体类型命名的 jsonl 文件；先读后写、写后回读。事件流/证据检索是截断的历史投影，不能当全量字段来源；定位账本也无需全工作区内容搜索：命令回执的沙箱横幅已声明受管审计目录存在，实体类型名机械给出文件名。
aliases: 改 lane 前先翻 lanes 账本, 事件流里 paths 被截断怎么办, 受管写之前读权威登记, 别拿截断事件拼 CAS 参数, 审计目录里定位 jsonl 账本
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:890:fe245aff5c3a0f20e751
evidence_refs: learning:learn:18c9aa7a44cd
created_at: 2026-12-02T19:35:35.309887+08:00
updated_at: 2026-12-02T19:35:35.309887+08:00
---
## Trigger
任务要求对具名受管实体执行 CAS 更新（工具合同带 expected_version），且需要该记录的完整当前 envelope（全量 paths/字段列表）作为入参；回执横幅已声明受管审计目录存在。

## Discriminator
主判别（发现前即成立）：(1) 沙箱横幅声明受管审计目录存在；(2) 实体类型名机械映射账本文件名（lane→lanes.jsonl）。次判别（已开始翻事件时）：事件流/证据回执载荷被截断（…），结构上不可能提供完整全量字段，继续在该来源换措辞重查只会重复截断。

## Short path
- 与 git 对账并行，一次有界 ls（或直读）受管审计目录下的类型账本；未知量：该实体权威登记在哪。
- 解析账本取 version/status/head/base/paths 全列表；未知量：CAS 的 expected_version 与完整 paths。
- 用 merge-base/diff 实测判任务判据；未知量：旧声明是否已被新基线取代且无独有功能。
- 判据满足→lane_update CAS：expected_version=账本读到的版本，paths=账本列表减释放项，不传其他字段；不满足→报真实阻塞。
- 回读账本验证 version+1、其余字段未波及；停止。

## Stop conditions
- 类型账本读出完整 envelope→发现阶段结束，直接进入判据/CAS，不再做任何内容搜索或事件挖掘。
- 类型账本不存在/不可读且无返回完整 envelope 的权威原生读工具→停止，不得用截断投影拼 CAS 入参，报阻塞。

## Verification
- CAS 后回读账本：version=expected+1、status/head/branch/base 不变、被释放项不在 paths、其余路径逐项保留。
- CAS 前核对：所用 paths 逐项来自账本原文，而非事件回执片段拼接。

## Counterexamples
- 任务要的是历史溯源（谁在何时改了什么）→event_stream 才是权威源，类型账本只有当前态。
- 子系统提供返回完整 envelope 的原生只读工具（如 lane_get）且账本文件不可直接读→用工具读，不翻文件。
- 非受管对象、无 CAS 合同、无类型账本可读→定向读取或常规搜索仍是对的第一步，本方法不适用。
- 事件回执载荷完整未截断且任务纯只读→可直接使用，不强制改走账本。
