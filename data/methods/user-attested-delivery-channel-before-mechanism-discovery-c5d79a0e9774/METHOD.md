---
method_id: user-attested-delivery-channel-before-mechanism-discovery-c5d79a0e9774
name: user-attested-delivery-channel-before-mechanism-discovery
description: 用户在任务消息里同时给出投递机制处方和亲自验证成功的实例（『需要在会话输入内容并发送』『刚才那条是我发的』）时，『用哪条通道送达』这一未知量已被用户回答，不要再对 docs/全仓文件/前后端源码做多面关键词扫掠找替代机制——本集 98 次调用、8 次失败中约 20+ 次耗在此，含 2 次越权拒绝与 2 次 60s 超时。剩余未知量只有三个：目标会话全 id（读 pending 投递 payload 一次取齐）、页面导航（可控浏览器 pages 清单已给出按 session id 寻址的 URL 模式，CDP 直达）、送达验证（ingress=web 落库回执＋目标 run 终态＋权威账本）。仅当处方通道被权限/系统回执证伪，或用户根本未指明通道时，才回到通道发现。
aliases: 照用户发成功过的路子发, 输入框直发, 别再找怎么送过去, 用户亲自演示过的发法
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:068f700c-1a64-4f60-97f2-6d84edb963dc:503:a82d38f241a5d746f29e
evidence_refs: learning:learn:ff57ffff94b2
created_at: 2026-12-19T18:10:45.075227+08:00
updated_at: 2026-12-19T18:10:45.075227+08:00
---
## Trigger
需要把内容送达其他会话/外部目标并推动其行动，且用户消息已含一条被其亲自验证成功的投递方式或明确处方动作面（如『那条是我发的』『需要在会话输入内容并发送』）。

## Discriminator
两条当时已可见事实叠加即清零通道未知量：① 用户消息同时含机制处方与成功实例（会话输入框发送、并点名自己发过的那条已送达）；② 浏览器 pages 清单已列出目标应用按 ?session=<全id> 寻址的页面 URL。①+② 在手即无需任何文档/源码检索即可动手，剩余未知量仅目标全 id、导航、验证。

## Short path
- 解析用户消息：提取已验证通道与成功实例，判定通道未知量已清零，不再为它做任何检索
- 一次有界命令读投递暂存 payload（如 data/interop/session/pending 对应条目），取得各目标 to_session 全 id 与待转达正文（未知量：目标标识）
- 对照浏览器 pages 清单确认 ?session=<全id> 的 URL 模式，CDP 新开 tab 直达目标会话页（未知量：导航）
- 聚焦目标页输入框，键入消息并发送（执行用户处方动作）
- 以落库回执（ingress=web、消息 index）验证送达，跟踪目标 run 至终态，并在权威账本复核终态（如 status=executed）
- 对已处理的 pending help_request 执行 resolve，结清队列残留

## Stop conditions
- 目标消息已落库（回执含 ingress=web/index）且目标 run 已启动或到达终态
- 权威账本确认目标任务终态后即停，不再探索其他投递机制
- 处方通道被权限拒绝或系统回执证伪——仅此时才退回通道发现

## Verification
- 落库回执的 ingress 与用户处方通道一致（web 输入框，而非文件收件箱等其他面）
- 目标 run 终态与权威账本状态相互印证（如对应建议条目 status=executed）
- 无未结清的 pending 投递残留（对应请求已 resolve）

## Counterexamples
- 用户未指明通道、目的只是唤醒停滞会话：不得默认用浏览器向输入框注入冒充用户意志，应走通道语义枚举与活跃/停滞/基础设施卡死三分类
- 处方通道与系统约束冲突（权限拒绝、通道纯拉取、目标需要精确参数的结构化调用而非自然语言消息）：处方不能凌驾回执，须回到通道发现
- pages 清单中没有目标应用或其 URL 不按 session id 寻址：导航未知量未解，做最小定位（如原生 UI 搜索）即可，但仍不为通道选择重扫文档/源码
