---
method_id: known-id-record-direct-address-via-store-source-contract-c7a58761af7a
name: known-id-record-direct-address-via-store-source-contract
description: 目标记录的精确 id 已被上游逐字给出，但列表类工具回执被截断（只列前 N 条或正文截断），目标不可见或拿不到完整原文时，第一个未知量不是『换哪个搜索面』，而是该 store 实现声明的 id 寻址契约。对仓库内与工具同名的管理源码做一次定向 grep，读出路径常量与存储布局（一记录一文件，如 <base>/<state>/<id>.json），再按契约拼出唯一路径直读，一次取回权威完整记录。对已知 id 做证据库搜索结构性必 miss（入站记录还不是本会话证据）；全库文件名/内容搜索只会命中依赖目录噪音；即便按收件人过滤列表成功，列表正文仍是截断的，权威原文只在文件里。
aliases: 收件箱翻不到指定的那条请求, 已知消息id怎么取完整原文, 记录文件在哪个目录, 先读存储实现再找文件, 全库搜索半天找不到刚收到的请求
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:682:e50347a2298b4875f513
evidence_refs: learning:learn:40589c97f3ef
created_at: 2026-12-20T08:12:26.979833+08:00
updated_at: 2026-12-20T08:12:26.979833+08:00
---
## Trigger
已知某记录的精确 id（注入/上游消息逐字给出），且该 store 的管理实现在可达工作区内；列表类回执截断导致目标不可见或正文不全，但任务需要完整权威原文。

## Discriminator
搜索扩散前已可见的事实：①列表回执自带截断元数据（pending 总数远大于已列条数、升序排序、目标时间戳最新），窗口缺席≠不存在，重复列举或换检索面无意义；②注入消息点明了所属工具名，工具名与 introspection 下实现文件同名，id 就是每记录一文件的文件名键。任一事实都足以把『所有检索面』缩成『一次源码 grep + 一次定向直读』。

## Short path
- 列表截断且 id 已知 → 唯一未知量：该 store 按什么键、把记录写到哪个路径？
- 按工具名定位管理实现，一次定向 grep 其存储布局/路径常量，得到 <base>/<state>/<id>.json 契约
- 按契约拼出唯一路径，直读该文件，取回含未截断正文的权威记录
- 逐字段核对记录 id/ts/from/topic 与注入声明一致 → 发现结束，转入任务本身
- 仅当声明的 pending 路径不存在时，才查同 store 其他 state 目录（如 done/）或扩大范围

## Stop conditions
- 直读到的记录 id 与正文和注入声明一致，且正文无截断标记——无需任何进一步发现
- 源码声明布局但 pending/ 与 done/ 均无该 id → 结论=请求不存在，如实 declined，不再搜索

## Verification
- 实际读取路径与源码声明的布局逐段一致（base 目录、state 子目录、id 作文件名）
- 记录字段（id、ts、from_session、to_session、topic）与注入事件声明互相印证后才据其行动

## Counterexamples
- store 实现不在可达工作区（外部托管服务）→ 无源码可读，应改用官方 by-id 查询参数或向发送方复核
- id 不是存储键：实现声明按查询/过滤寻址（append-only 日志、数据库）→ 用其声明的过滤接口，不要拼路径直读
- 只有主题、没有精确 id → 本方法不适用，按高区分度内容搜索才是正确起点
- 工具本身支持按 id 取单条记录 → 优先官方接口，源码推导路径只是接口缺失时的回退
