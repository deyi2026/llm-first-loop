---
method_id: next-step-recommendation-from-task-gate-map-no-history-sweep-e0d8f24618c3
name: next-step-recommendation-from-task-gate-map-no-history-sweep
description: 长期 Goal 大部分任务已终态、剩余项被门槛（时间窗/外部会话产物/需用户资源）门控时，『下一步建议』的骨架直接取自任务面自报的门槛结构：先把每个剩余验收子项映射到『现在自主做/需用户给窗口/到点唤醒触发』三分类，再只对决定映射的事实做定点读取——沿 checkpoint 点名的并发会话与其最新验证包，读观察记录核实窗口截止与唤醒哨兵绑定，读根因文档确认可立即开工项；映射完成即停止。blocked=0 时计划全文复读、全量 help 收件箱、git 历史、audit 清单属 post-sufficiency，其内容不进入建议映射。
aliases: 下一步建议怎么给, goal 还剩什么怎么排收口顺序, 观察窗到点谁被唤醒, 别翻旧账直接给建议, 剩余任务分立即/等窗/到点
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:9354:5c6d450851d63e15225f
evidence_refs: learning:learn:6f03f02f8a32
created_at: 2026-12-21T15:53:58.496571+08:00
updated_at: 2026-12-21T15:53:58.496571+08:00
---
## Trigger
用户对长期运行、多数任务已终态的 Goal 请求下一步建议或收口排序；任务 frontier 自报仅剩少数 open 任务、blocked=0、ready=0，剩余子项由时间窗、外部会话产物或用户资源门控。

## Discriminator
进入任何宽读取前，frontier 与开放任务的验收原文已逐条点名剩余子项及其门槛（窗口截止时刻、依赖的并发会话、需用户资源），checkpoint 账本也已点名接办产物的并发会话——因此凡不能改变『子项→三分类』映射的读取（计划全文、help 收件箱全量、git log、audit 清单）在当时即可判定为无信息增量。

## Short path
- 读 frontier 与每个 open task 的验收原文，列出剩余子项并标注门槛类型（时间窗/外部会话产物/需用户资源/可立即自主）。
- 只对门槛事实做定点读取：按 checkpoint 点名的并发会话或一次按时间排序的目录发现定位其验证包，读观察记录拿窗口截止与哨兵绑定，读根因/复现文档确认可立即开工项。
- 核实到点唤醒绑定：哨兵绑定的 goal/会话是否本会话；绑定他处或缺失时，把『现在为本会话建哨兵』列为立即动作。
- 把每个剩余子项映射到 {立即自主 / 需用户窗口 / 到点触发}，按依赖与不可逆性排序输出建议，停止。

## Stop conditions
- 每个剩余验收子项都有了归属（自主/用户/定时），且到点唤醒的绑定对象已核实。
- 待办动作所需事实均来自权威面（验收原文、点名并发会话的验证文档），无未决未知量。

## Verification
- 建议逐条回指门槛事实：验收子项、窗口截止时刻、哨兵及其绑定 goal/会话、根因文档路径。
- 对每个已做的工具调用能回答它改变了映射中的哪一项；答不出即属 post-sufficiency，应砍掉或停止。

## Counterexamples
- frontier blocked>0 或存在未决 help_request：拉收件箱/排查阻塞源是必要读取，本卡不豁免。
- 验收要求逐字引用计划/章程原文（如把某节验收原文绑定进新任务）时，读计划对应节是定点读取而非历史面扫读。
- checkpoint 未点名并发会话、验证包位置未知时，一次按时间排序的目录发现是合法第一跳（本集正靠它定位并发会话验证包），不属历史面宽枚举。
- 剩余项需要新实现而非门槛裁决时走正常实现流程；本卡只约束『建议合成』阶段，不约束后续编码与验证。
