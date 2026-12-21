---
method_id: capped-projection-pivot-to-named-ledger-one-pass-10a1adf719f4
name: capped-projection-pivot-to-named-ledger-one-pass
description: 状态投影/快照类工具的回执被字节上限截断时（range.complete=false、next_start>0），不要分页拉全投影，也不要先枚举目录；若任务上下文已具名其底层台账文件，就对它做一次脚本化单遍聚合：先出分状态计数并与投影头/已知分诊对账，再逐项抽取所需字段。若逐项分类必须与系统分诊一致，用分诊显示文案做定点 grep 从源码找回映射表与 fail-closed 默认（未知归人工桶），机械套用到每行，不凭标签猜语义。以计数恒等式闭环对账，而不是靠多读几遍确认。
aliases: 快照截断只给一页, 投影拿不全直接扫账本, 别一页页翻接口回执, 分诊计数对不上账, 去源码找分桶映射, 一遍脚本数清队列状态
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:068f700c-1a64-4f60-97f2-6d84edb963dc:1137:ceecb8400716ddbc6278
evidence_refs: learning:learn:8a6d79d2e493
created_at: 2026-12-19T19:10:30.124953+08:00
updated_at: 2026-12-19T19:10:30.124953+08:00
---
## Trigger
需要对一组队列/账本条目产出逐项明细（分类、处置、落盘清单），而投影/快照工具回执明确显示只覆盖部分（complete:false、next_start 已给出），且其底层台账文件路径已在任务文本中被具名。

## Discriminator
两个当时已知事实：回执元数据当场标出快照不完整（complete:false / next_start>0）；目标台账路径已在目标文本里点名（如“台账 data/audit/merge_queue.jsonl”）。二者合起来把“如何拿全 N 项”从分页/目录枚举缩成对该文件的一次流式聚合。

## Short path
- 先读回执的 coverage/range 元数据：complete=true 则直接用投影，不碰文件
- 不完整且台账路径已具名 → 跳过分页与目录枚举，单遍脚本聚合：先出分状态 Counter，断言目标子集计数（failed==58）与投影头一致
- 逐项分类需与系统分诊对账时，用分诊显示文案定点 grep 源码，读映射表与判类函数（含未知/空 fail-closed 默认），机械套用到每行
- 产出逐项明细并落盘，以“分项之和==投影分诊”恒等式收口

## Stop conditions
- 聚合子集计数与投影头/已知分诊一致，且每项分类都有映射出处 → 停止发现，进入产出
- 台账计数与投影不一致 → 停止继续读，先查两套结算规则或行版本语义差异，不盲目改数

## Verification
- 单遍聚合的分状态 Counter 与投影头总数、任务给定分诊三项之和逐一对上（如 29+13+16==58）
- 改动落账后用权威投影面重查一次（如在途视图）确认计数变化符合预期且未误伤其他行

## Counterexamples
- 投影回执 complete=true 且已含全部所需字段——直接用投影，直读文件是多余动作
- 任务目标恰是投影实时计算的派生字段（当前 slot 占用、对最新 main 的 stale 判定）而原始行不含——直读台账会拿到过期值
- 并发敏感的当前态读取（账本标注未闭合 TOCTOU 竞态）——走工具接口，不做文件直读
- 账本是追加式且同一对象存在多版本行——单遍计数会重复，须先按对象取最新版本再对账
