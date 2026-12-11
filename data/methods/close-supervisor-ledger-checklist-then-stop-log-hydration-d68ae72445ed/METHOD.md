---
method_id: close-supervisor-ledger-checklist-then-stop-log-hydration-d68ae72445ed
name: close-supervisor-ledger-checklist-then-stop-log-hydration
description: 派单指令逐字枚举要保留的账本条目（退出码、输出结论、统计）时，该枚举是闭集：每条对应一个可核对的权威观察——终态回执的 exit、覆盖日志末尾 summary/footer 的 hydration 段、evidence_ref+blob_sha256。逐条核对，全部已覆盖即写报告收口；清单外的段落（再确认各阶段 banner 命名、巡览警告文本）不在合同内，读取属于 post-sufficiency 动作。确需补段时，用回执暴露的 count/next_start/已知行号做锚点跳转，不按固定小步长在密集测试输出行间盲走——盲走每次落在两个地标之间，多段读取可能连续脱靶，白白扩张轮次。
aliases: CI 跑完还要读多少日志, 截断日志怎么补末尾统计, 对完清单就收口别再翻, 别为确认阶段名来回翻日志, 行号锚点定位日志段落, 报告里需要留哪几样
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1aea9a62-4f51-4206-bd31-71698aadd93b:58:15487d4cbeb6fe988f1f
evidence_refs: learning:learn:5513f4284b2d
created_at: 2026-11-28T15:23:16.463433+08:00
updated_at: 2026-11-28T15:23:16.463433+08:00
---
## Trigger
长任务（后台 CI 门禁等）wait 返回终态后，需要从被截断的完整输出日志中留存受管账本，且任务指令已逐字列出要保留的账本条目；日志只能经有界 range hydration 分段读取。

## Discriminator
指令枚举的账本条目是闭集：退出码=wait 终态回执的 exit；输出结论与统计=覆盖日志末尾 summary/footer 的 hydration 段（回执自带 count/next_start/blob_sha256 证明已读范围）。核对'每条是否已有权威观察'是纯机械判断；清单外事实（如阶段 banner 复核）在发起读取之前即可判定为无未决未知量。

## Short path
- 终态回执先落账 exit，覆盖'退出码'条目。
- 一次指向日志末尾的 hydration（按回执给出的总行数/next_start 推算起始行），覆盖 summary/footer，落账'输出结论+统计'条目，并记录 evidence_ref 与 blob_sha256。
- 对照指令清单逐条打勾；每条都有权威观察即写最终报告并停止。
- 若某条未覆盖（如 next_start 显示尾部仍有未读行而结论未见到），只做一次锚点续读补齐该条；不发起清单外的浏览式读取。

## Stop conditions
- 指令枚举的每条账本条目都有带 provenance 的观察：终态 exit、末尾 summary/footer 段原文、evidence_ref+sha256。
- 最终报告已写入账本，本 run 不再产生新的日志读取调用。

## Verification
- 逐条核对清单→观察映射：退出码来自终态回执，结论/统计引用末尾 hydration 段原文，不凭记忆转述。
- 检查已读 range 的 next_start：尾部仍有未读行且 footer/summary 未在已读内容中出现时，清单未闭合，须锚点续读而非宣布完成。
- 收口后统计 post-closure 日志读取调用数应为 0；每多一次都对应清单内一条尚未覆盖的条目。

## Counterexamples
- 指令要求整理全部阶段详情或完整日志时，banner 与分段确认在合同内，提前收口会漏项。
- 终态回执 exit≠0：所需产物变为失败原因与失败段定位，闭集内容不同，应锚点读取失败区段而非只看 summary。
- 末尾 hydration 段 coverage 标 source_partial、summary 行未落在已读范围：清单未闭合，继续锚点续读（此时适用'分段读取不得下不存在/未见结论'的另一张卡，不适用本卡收口）。
- 指令未枚举留存条目、日志是唯一真值来源时，按结构化做较完整的分段提取可能是合理成本，不适用本卡。
