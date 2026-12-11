---
method_id: hash-classify-own-uncommitted-vs-counterparty-candidate-head-before-writ-0ec3309bbe38
name: hash-classify-own-uncommitted-vs-counterparty-candidate-head-before-write-or-handoff
description: 多方受管协调任务（授权仅含核验/保全/协调，写与不写取决于待发现事实）中，自己 lane 有未提交成果而账本/广播显示另一会话候选已覆盖相同路径：先用精确 id 字段相等解析原生账本（每 id 取最后一条，禁止子串 grep），由记录直接取各方 head/worktree/paths 构成比对面；把自己工作树全部未提交文件逐个 SHA256，与对方候选 head 同路径内容逐字节比对，分四类：完全一致/已被取代/真实分歧/仅我持有。分类直接裁决行动：零独有价值→不写并推荐唯一 writer；真实分歧→具名列报 SHA 不覆盖；仅我持有→哈希清单写入持久协调件保全。全程只读+原生 help 通道发最小请求，不关闭有未保全工作的 lane。相比路径级重叠猜测或全仓枚举，把冲突空间缩到少数真分歧文件。
aliases: 多个会话同时改一个文件谁该写, 工作树成果和别人候选撞车了, 比比哪些改动是我独有的, 别重复实现先看对方收到没有, 交接前给没提交的东西逐一记账
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:3290:f80ff0bc1094b0e67101
evidence_refs: learning:learn:af7e8d3dde85
created_at: 2026-12-07T10:25:16.035849+08:00
updated_at: 2026-12-07T10:25:16.035849+08:00
---
## Trigger
任务文本只授权核验/保全/协调且明示『若实际冲突或权限不足不抢写』；自己名下工作树有未提交成果；原生账本或广播显示另一会话的候选 lane 已登记并覆盖相同文件路径。

## Discriminator
双方的可字节比对面在动手前已存在：对方 lane 权威记录给出 head SHA 与 paths（覆盖自己全部相关路径），自己工作树 dirty 清单在手——『是否有冲突/谁该写』可由逐文件内容哈希分类机械裁定，无需路径级猜测、全仓枚举或试探性写入。

## Short path
- 按任务点名的精确 id 做一次有界 store 定位，随后按 id 字段相等解析账本、每 id 取最后一条记录，拿到各方 head/worktree/paths/owner/status——下游物理路径全部由记录导出，不发起全仓 find/grep
- 对自己相关工作树清点全部未提交文件并逐文件 SHA256
- 与对方候选 head 同路径内容逐字节哈希比对，分四类：完全一致/已被对方更新取代/真实分歧/仅我持有
- 按分类行动：零独有价值→不写并推荐对方为唯一 writer；真实分歧→具名列报两侧 SHA 不覆盖；仅我持有→把哈希清单写进持久协调件正文保全
- 经原生 help_request/help_resolve 发最小请求（唯一 writer、base 选项、不重复应用承诺、记录更正），有未保全工作的 lane 保持 open
- 报告仅含账本/回执可审计事实后停止

## Stop conditions
- 重叠裁定、保全哈希、对方候选状态、历史 help 回执均已由权威记录/回执验证
- 协调件已发出并取得收件回执
- 发现需要新开发授权的写路径且授权不足→冻结全部回执与哈希，转 blocked 交接，不抢写不试写

## Verification
- lane 记录按 id 字段相等解析并取 last record；子串命中只算引用不采信
- 每个一致/分歧判定给出两侧逐字节 SHA，不接受同名同路径即同内容的推断
- 保全哈希可在收件箱/协调件回执中回读
- 未关闭任何 head 为空或含未保全工作的 lane

## Counterexamples
- 对方候选无可读 head 或未登记 paths：比对面不存在，只能保全+询问归属，不得下『零独有价值』结论
- 自己对目标文件持明确写授权且为权威属主，对方仅为引用方：分类后应正常推进/合并，不适用让出唯一 writer
- 路径零重叠的干净新开发：直接开发，不需要此裁定管线
- 对比对象是陈旧快照或废弃分支而非当前权威候选：先钉权威来源，否则比对结论无效
