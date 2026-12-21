---
method_id: wake-delivery-as-recipient-key-filter-truncated-help-inbox-ca238a691f1a
name: wake-delivery-as-recipient-key-filter-truncated-help-inbox
description: 在截断的协助收件箱中定位一条已知 id 的请求时，不要换检索面（对证据库搜刚注入的请求 id 必然 miss：入站请求还不是本会话证据），也不要重发同一截断清单，更不要下探文件系统做全库 glob（超时）。用已证明的寻址键做一次定向过滤：唤醒注入事件本身证明该请求的收件人就是本会话，取本会话完整 id 后按收件人字段过滤清单，最新目标即出现在过滤结果头部；回执的截断元数据（pending 总数、已列条数、升序排序）明确说明『可见窗口缺席≠不存在』。定位后逐字段核对与注入声明一致再应答，只处理授权范围内该一条，不触碰其余积压。
aliases: 收件箱截断找不到那条请求, 几百条协助怎么定位自己那条, 唤醒我的请求在收件箱里核对, 前50条里没有最新的怎么翻, 按会话号过滤协助收件箱
status: candidate
source_model: glm/glm-5.3
source_episode_refs: episode:17c2f4df-12cb-4dce-9325-30433f51c326:35:ac4e64fc4b5f4c654d3f
evidence_refs: learning:learn:9d2bf8c87dcd
created_at: 2026-12-20T07:47:09.280214+08:00
updated_at: 2026-12-20T07:47:09.280214+08:00
---
## Trigger
本会话被 help_request(wake=true) 注入唤醒，需核实并应答一条已给精确 id 的协助请求；help_inbox 回执显式声明截断（如 pending=279 仅列最旧 50 条），目标条目不在可见窗口。

## Discriminator
两条当时已知事实：①唤醒注入消息本身声明该请求触发了本会话运行——投递事件已证明收件人就是本会话，收件人字段是现成的过滤键；②回执明示 items 已截断、按时间升序、counts 为全量——目标恰为最新入队，缺席可见头部是必然结果，不构成『不存在』的证据。

## Short path
- 读注入消息拿到请求 id 与发件方（未知量：要核实的记录是哪条）
- 按任务点名调一次 help_inbox，从回执读截断元数据与排序方向，判断目标时间戳落在截断窗外
- 取本会话完整 id（coordination_status 的 self 字段或运行时配置，一次即可）
- 以收件人=本会话 id 过滤 help_inbox，在过滤结果头部定位目标条目，逐字段核对 id/发件方/need/wake/ts 与注入一致
- help_resolve 应答 resolved 即停；不触碰其余积压、不链式唤醒

## Stop conditions
- 过滤结果中找到字段一致的条目且应答回执 state=resolved 即停
- 过滤结果不含目标 id 且无法解释时不再换面加码，如实 declined 并说明缺口
- 任务只授权这一条请求时处理完即止，其余 pending 不属于授权范围

## Verification
- 目标条目各字段与注入消息声明逐项一致，收件人=本会话完整 id
- help_resolve 回执 state=resolved、by=本会话完整 id
- 未对收件箱其他条目做写操作、未向其他会话发起新唤醒

## Counterexamples
- 目标条目已在首次清单可见窗口内（小集合或目标恰为最旧）→ 直接读取并应答，收件人过滤是多余动作
- 注入不可归因于该请求（无 wake 标记/来源不明）或请求为广播（收件人为空）→ 收件人过滤会漏掉目标，应改用时间窗/发件方/goal 等键在队列 API 上缩小
- 队列 API 无任何过滤参数 → 方法前提不成立，需另找权威读取途径，而不是下探文件系统做全库 glob（会超时）
- 要核实的不是收件箱记录本身而是外部事实（lane/PR/部署状态）→ 属逐项权威面探针场景，本卡只解决『在截断队列内定位已知 id 条目』
