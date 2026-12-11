---
method_id: truncated-listing-missing-named-record-read-store-by-key-direct-36da5c63823a
name: truncated-listing-missing-named-record-read-store-by-key-direct
description: 点名读取/应答一条带唯一 ID 的记录（协作请求、队列项、账本条目），而列表回执明示截断（counts 为全量、仅显示部分）且目标不在展示窗口时：把该 ID 当作 store 主键，直接对工具描述已声明的存储目录做一次定点读取（定位目录→按 ID 命名的文件直读；键不在文件名时，做一次限定在该目录内的精确 ID 检索），核对读到的 ID 与点名一致后应答/结算。禁止：换过滤参数反复重发同一截断列表（排序与上限不变，结构上不可能命中新条目）；在实现源码里宽 grep（存储关键词、工具名）重新考古描述已声明的布局；用全仓搜索找单条记录。
aliases: 只显示前50条找不到那条消息, 工单号在手直接取全文, 翻页翻不到指定的请求单, 别一直刷列表等它出现, 消息中心按单号定位
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:1239:2b70e4204e8be8e3f693
evidence_refs: learning:learn:a6199f9aa4b6
created_at: 2026-12-04T23:31:41.834494+08:00
updated_at: 2026-12-04T23:31:41.834494+08:00
---
## Trigger
任务点名一条带唯一 ID 的收件箱/队列/账本记录需读取或应答；列表工具回执含 counts>展示数 的截断声明，且展示窗口被固定排序的旧条目占据、目标不在其中。

## Discriminator
当时已可见三事实：①用户文本逐字给出记录 ID；②列表回执自带截断声明（总数132仅显50、按时间升序的旧条目窗口）——重发该通道不可能让近期条目进入窗口；③工具 Schema/描述已声明 store 布局（收件箱 pending/ 目录）。三者合并把下一跳从'枚举全部132条+源码考古'缩成'按 ID 的一次定点读取'。

## Short path
- 核对截断/排序声明与目标 ID 的唯一性，判定列表通道对该目标无效，跳过重发
- 对 Schema/描述点名的存储目录做一次定位探针（ls 该目录，或按 ID 直读对应文件）
- 若键不在文件名，做一次限定该目录内的精确 ID 内容检索；不进实现源码、不全仓扫
- 读出记录，逐字核对回执 ID 与点名 ID，取 need/body/引用字段
- 按内容起草应答并用该 ID 走权威 resolve/结算入口，停止；不再触碰列表通道

## Stop conditions
- 已按 ID 读到目标记录且回执 ID 与点名逐字一致
- store 目录确认无此 ID → 转不存在/已结算/归档分支如实上报，不继续扫源码

## Verification
- 读取回执中的记录 ID/键与被点名 ID 逐字一致
- 应答/resolve 回执引用同一 ID（状态如 resolved）

## Counterexamples
- 没有唯一 ID、只有模糊主题或时间段 → 只能先列表/搜索，本方法不适用
- 列表未截断（counts==展示数）且目标缺席 → 缺席即存在性证据，走不存在/归档分支而非按 ID 硬找
- store 键不是记录 ID（如按会话分文件、ID 只在载荷内）且无文档声明寻址方案 → 先做一次寻址方案确认，不盲猜文件名
