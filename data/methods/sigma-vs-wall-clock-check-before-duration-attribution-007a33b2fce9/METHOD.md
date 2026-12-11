---
method_id: sigma-vs-wall-clock-check-before-duration-attribution-007a33b2fce9
name: sigma-vs-wall-clock-check-before-duration-attribution
description: 分析并行 CI/测试/构建报告的逐项耗时前，先做零成本算术核对：各组（按文件/模块/shard 聚合）Σ时长 对比 报告总墙钟。若某组 Σ 超过墙钟，且已在手证据声明分发粒度无法把该组拆到多个执行器（如 loadfile 以整文件为调度单元），则该超出只能来自度量记账不互斥（含 setup/teardown、重叠计时），而非新的并行机制；排行方向可用、绝对值不可作为调度/容量决策依据。凡想用一个机制解释『聚合超出总量』时，先对照已声明的执行方案能否产生该现象。
aliases: 测试耗时加起来超过总时长, 报告时间对不上是不是统计错了, 逐条用例时长能直接相加吗, 慢用例定位该信哪个数, 并行跑测的耗时怎么归因
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:7308:d983815c192d632adfc9
evidence_refs: learning:learn:5bf43714483a
created_at: 2026-12-07T23:27:48.544912+08:00
updated_at: 2026-12-07T23:27:48.544912+08:00
---
## Trigger
拿到并行运行报告（junit XML、构建或剖析日志）需要解读逐项/逐组耗时，并据此做归因或调度建议时。

## Discriminator
某组 Σ时长 > 报告总墙钟，而当时已在手的证据（用户陈述、runner 配置、调度器说明）表明分发粒度不会把一组拆到多个执行器（例如整文件作为单一调度单元分派给单 worker）。

## Short path
- 解析报告，按组聚合耗时并记录总墙钟
- 先做 Σ ≤ 墙钟的算术核对，标记违例组——这一步零工具成本
- 从已在手证据确认实际分发模式，判定一组能否被拆到多个执行器
- 若不能拆分，将超出归因于度量记账不互斥：Σ 仅用于排序，不据此提并行度/调度改动；需要时再核计时器记账语义（是否含 setup/teardown）
- 对 top 慢例继续做源码级归因，权威来源确认即停

## Stop conditions
- 各组 Σ 均 ≤ 墙钟，度量可能互斥，转入常规归因流程
- top 慢例成因已由源码/权威证据核验，且未重跑被禁的运行
- 既无法确认分发粒度也无法确认记账语义时，如实标注未决而非断言机制

## Verification
- 在结论中引用复算出的 Σ−墙钟差值作为归因依据
- 分发模式以 runner 脚本/调度器源码或显式声明为准，不用默认假设
- 判定度量缺陷前排除重复条目与重跑插件导致的 Σ 虚增

## Counterexamples
- 分发按用例粒度或组可被拆分（work-stealing/each 类模式）时，Σ > 墙钟是并行重叠的正常结果，不能据此判度量缺陷，应把 Σ 解读为多执行器重叠耗时之和
- 报告含重复用例或 rerun 插件时，先去重/排除虚增再判断
- 墙钟本身不可信（日志截断、跨段拼接、报告生成中断）时算术核对无效
