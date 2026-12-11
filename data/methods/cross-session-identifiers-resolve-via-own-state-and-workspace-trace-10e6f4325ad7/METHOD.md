---
method_id: cross-session-identifiers-resolve-via-own-state-and-workspace-trace-10e6f4325ad7
name: cross-session-identifiers-resolve-via-own-state-and-workspace-trace
description: 交接/续跑指令只用跨会话标识（help_request id、其他 lane 的 head SHA、冻结标签缓存目录名、他人引用的证据哈希）指名要定位/核验的制品时，不要先做全树文件系统扫描，也不要在当前会话证据库反复换词搜——该库回执自declare scope=current-session，结构上装不下别的回合/他人的制品。把标识的出身与索引对齐：自己上轮的走持久化 task-state（结论、路径、冻结SHA都在）；其他 lane/人的走 workspace 范围统一事件流，action_trace 内嵌每次引用的完整 tool_call 载荷。锚点钉住后才做定向读取与哈希比对。
aliases: 交接消息提到一堆id怎么找, 上次对话的东西找不到, 别的lane别人的东西定位不到, 先恢复上一轮的结论再继续, 别一上来全盘find, 搜索落空后去哪查
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:2021:a3268f30e4323d3a4a91
evidence_refs: learning:learn:033172aca510
created_at: 2026-12-05T18:07:17.923394+08:00
updated_at: 2026-12-05T18:07:17.923394+08:00
---
## Trigger
交接/续跑指令以跨会话标识具名制品（help id、他 lane head SHA、冻结标签目录名、他人核验过的证据哈希），未给直接路径，需定位并核验其当前状态。

## Discriminator
指令措辞本身已标明标识出身是别的回合/他人（『ChatGPT已核实』『D2 help』『B gate』）；且证据库首条 miss 回执显式声明 scope=current-session Evidence——一个结构上不可能含跨会话标识的范围。两者在最早摩擦点前就可见：缺的不是『再搜几次』，而是换能装下这些标识的索引。

## Short path
- 把指令点名的标识分两类：自己上轮制品 vs 其他 lane/他人制品
- 自己类：先读持久化 task-state，直接取上轮冻结SHA、路径与结论，不重推导
- 他人类：按标识键发一次 workspace 范围事件流查询，从 action_trace 载荷提取物理锚点（help_request 正文、lane_update head_sha、命令内嵌缓存路径）
- 锚点钉住后才定向读取/sha256 比对；汇总类 JSON 的 per_owner 计数可直接回答『N条净零』类问题
- 逐条对照指令引用的哈希/计数验证；每个具名未知量都有出处即停止

## Stop conditions
- 指令点名的每个标识都有了确认锚点（路径/lane/help id），且哈希或 trace 相符
- 指令列举的每项核查都有来自范围正确权威源的答案，不再扩散补搜

## Verification
- 定位依据必须是真实调用过该制品的 action_trace（help_request 正文、lane_update head_sha、内嵌路径的命令），不是关键词巧合命中
- 制品身份用哈希/计数与指令引用值复核（证据 JSON sha256、to_sync/same_as_base 等）
- trace 只证明『曾被引用』不证明『仍在』——定位到的制品须复读现内容后再下结论

## Counterexamples
- 标识出自本会话/当前回合：当前会话证据库就是范围正确的快索引，不必切 workspace 事件流
- 事件流保留期覆盖不到标识诞生时刻：改对已知根（如缓存根）做定向目录枚举，仍不中再退 git 发现，而非全树扫描
- 任务是无具名标识的开放式发现：没有索引键，宽发现本身合理，本方法不适用
- trace 命中只是历史引用，制品可能已被移动/删除：trace 只缩范围，现内容未核实前不得宣称结论
