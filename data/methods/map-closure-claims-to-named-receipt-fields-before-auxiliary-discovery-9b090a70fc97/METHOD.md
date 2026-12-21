---
method_id: map-closure-claims-to-named-receipt-fields-before-auxiliary-discovery-9b090a70fc97
name: map-closure-claims-to-named-receipt-fields-before-auxiliary-discovery
description: 收口/终局核验指令点名单一权威工件（如 git sha:path 的合并回执）时，先把它当核对清单：先验其身份（指定 sha 可读、路径与 goal 匹配、main 实际含 head 提交），再把待核声称逐条映射到它的字段（verdict/lane/head/merged_at/review_history/gates/merge_queue/post_merge）。已映射的声称以该工件收口，必要时只对这一个 named 文件做定点分段读取，不动全局枚举面（数百项历史队列快照、宽关键词证据扫描）；回执确无对应字段的事实（如签发时刻）做一次指向唯一持有者的定点探测，探不到就如实声明缺口。lane 已合并后，活动队列视图只剩历史条目且常被截断，查不到目标 lane 属预期，不是冲突信号。
aliases: 按合并回执逐项对账, 证据回填怎么核验, 队列快照里翻不到刚合并的 lane, 签发时刻回执里没有怎么办, evidence 引用检索落空后怎么取, 收口前清点回执已证字段
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1345:a3ffaff648a25b5f14b0
evidence_refs: learning:learn:8a6daffd3da1
created_at: 2026-12-18T18:12:25.467800+08:00
updated_at: 2026-12-18T18:12:25.467800+08:00
---
## Trigger
任务合同（如证据回填）点名一个含精确 sha:path 的权威回执，要求逐项核对其声称后通过 update_goal 关闭 goal，且明确禁止重做已完成步骤、禁止制造新动作。

## Discriminator
读取回执后、发起任何枚举式调用前已可见的事实：回执自身已载明 lane 合并终态（merged_at、main_sha_after==head、branch_disposition），其余待核声称各自锚定一个已具名的工件或记录键（补证文件路径、queue_id、ESC 编号）——每个都是可定点探测的键；而该 lane 已离开队列活动集，历史快照不提供其有效终态视图，宽关键词会话检索也常因过度合取落空。

## Short path
- 按指令精确 sha:path 一次 git show 取回执；未知量：工件是否真实且身份一致（verdict/lane/head 与 goal、checkpoint 对齐，独立 git log 佐证）。
- 把声称逐条映射到回执字段；未知量：哪些已被字段证明、哪些是真缺口。对已取回执未见段落做同文件定点 grep/分段读取，不换 store。
- 真缺口各做一次指向唯一持有者的定点探测（如 verify_receipt_request 记录、审批日志）；探不到→声明缺口而非继续 hunt。
- 命令级 evidence 引用：会话 evidence 库用单一区分键（回执路径片段/短 id）检索，或 list_evidence 最近窗口直取；一次到位即止。
- update_goal 留回执路径＋真实 evidence refs＋如实缺口说明，停止。

## Stop conditions
- 所有声称均已映射到已验身份回执的字段、命令级 evidence refs 已取得 → 立即收口，不再取队列快照或追加同义检索
- 回执身份核验失败或字段与 checkpoint/声称冲突 → 停止报告冲突，转入状态冲突裁决，不硬关闭 goal
- 真缺口一次定点探测无果 → 如实声明缺口及其对结论的影响后停止

## Verification
- 每条核对结果可引用『回执字段名=值』或一个真实 evidence:// ref；不得以『检索有命中』替代字段级引用
- 回执身份三重验证：指定 sha 可读、路径与 goal 匹配、独立 git log 确认 main 实含 head 提交
- 最终报告单列『未能直证项』及其间接确认链

## Counterexamples
- lane 仍在 verifying/尚未合并：此时回执尚不存在，活动队列快照才是权威终态源，应先查队列而非找回执
- 点名回执身份不成立（sha 下无此文件、路径不符、与 checkpoint 冲突）：属状态冲突仲裁，需要独立取证面，不适用清单收口
- 声称涉及回执无法证明的运行时事实（部署 generation、服务健康、签发的精确 wall-clock 时刻）：必须另读对应状态面或声明缺口，字段清单不覆盖
- 指令未点名任何权威工件、只有叙述性声称：先广域发现定位权威工件，之后才进入本方法
