---
method_id: cross-session-receipt-reuse-locate-via-listing-clustering-not-resweep-14a6e969e610
name: cross-session-receipt-reuse-locate-via-listing-clustering-not-resweep
description: 收口/回填任务要求复用产生于更早会话的回执（push、准入、远端核验等）但未附 evidence ref 时：用户已指名路径的工件直接读取入证；其余用 list_evidence 近窗列表定位——每条已带 source=工具标签 与 acquired_at，早于本会话起点、彼此相邻、且与用户点名动作链对应的簇就是候选，逐个按 ref 水合确认。出处在消息或列表元数据里已声明的回执，不要再做工作区文件名扫描或叙事化关键词检索：目标要么是本地不会存在的产物（合并经外部系统完成），要么措辞无法逐字命中历史回执内容，这类枚举只是对已答未知量的重扫。
aliases: 跨会话回执怎么定位, 复用之前的回执去哪找, 交接单回执如何引用, search_evidence 搜不到历史回执, 按时间戳找历史回执
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:2614:ae018a002c71b4c8455b
evidence_refs: learning:learn:b6d4c22527df
created_at: 2026-12-19T08:27:59.888745+08:00
updated_at: 2026-12-19T08:27:59.888745+08:00
---
## Trigger
交接/收口指令列出待复用的回执清单（合并回执、受管 push 回执、准入/核验回执等）但不附 evidence ref，且这些动作发生在本会话开始之前的更早会话。

## Discriminator
两处当时已知事实：① 用户消息已声明部分回执的出处——合并经外部系统（GitHub）完成、原始回执在指名 JSON 路径，即"现有 merge receipt"就是该文件而非某个本地 lane 文件；② list_evidence 近窗输出已给出每条 source=工具:标签 与 acquired_at，待复用回执呈现为一个早于本会话起点、彼此相邻、与用户点名动作链（push→远端核验→准入）对应的时间簇。

## Short path
- 先读用户指名路径的权威工件（外部系统回执 JSON）并读入证据，核对其字段；
- list_evidence 近窗列出候选，按 acquired_at 过滤出早于本会话起点、时间相邻、与点名动作链对应的 2-4 个 ref；
- 逐个按 ref 水合，确认内容身份（工具、参数、时间戳与用户声称的动作一一对应）；
- 需要本地实算的核验用定点只读 git 命令（父提交、合并树与候选树 sha 相等、对已部署基线的差异清单）；
- 回填 Goal 终态并附全部 evidence refs，停止。

## Stop conditions
- 用户点名的每份回执都已持有正式 evidence ref（水合确认）或指名工件，且内容与待核声称逐条吻合；
- Goal 终态已回填、证据引用齐全，不追加任何确认性动作。

## Verification
- 每个引用 ref 水合后的内容（工具名、参数、acquired_at）与用户声称的动作一一对应；
- 本地 git 实算值（父提交、树 sha、差异文件清单）与指名回执字段逐字相等。

## Counterexamples
- 回执从未进入证据登记面（纯外部系统产物且未镜像）：列表水合必然取不到，此时才做宽搜索或向用户索要原始回执；
- 要取 ref 的是本会话刚执行的工具调用：登记在近窗列表头部直接可见，属另一场景，不需要跨会话时间簇聚类；
- 用户未声明任何出处、目标工件类别完全未知：文件名/内容扫描是合理的第一步；
- 指名工件字段已完整覆盖全部待核声称：把它当核对清单逐条映射收口即可，无需再定位会话内历史回执。
