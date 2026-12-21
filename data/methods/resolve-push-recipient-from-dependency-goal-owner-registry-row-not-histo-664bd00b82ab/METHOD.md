---
method_id: resolve-push-recipient-from-dependency-goal-owner-registry-row-not-histo-664bd00b82ab
name: resolve-push-recipient-from-dependency-goal-owner-registry-row-not-history-sweep
description: 需要向某个外部依赖（他人 Goal 下的 Task、待签发授权等）的负责方催办/推进时，收件人地址已由依赖自身的标识链给出：依赖 Task → 其 Goal → 协调注册表行的 owner 会话与 last 活跃时间（own task-state 通常也已写明 owner 及可否直写）。直接按该地址发送带 wake 的推进消息，并把用户『直到完成/不应等待』物化为挂定时的只读复核循环；不要用全 workspace 历史事件流回挖数天前的 trace、ls/find 扫目录或重复解析账本来重新推导已在手的归属事实。只有注册表行缺归属、或要回答的是『当时发生了什么』这类历史取证问题时，历史流/账本检索才是合法首步。
aliases: owner 依赖找哪个会话推进, 催一下对方会话别干等, 怎么知道任务归哪个会话管, 到点自动复核对方进度, 唤醒消息发给任务归属方
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:327:22063a9d6363c8bb61ef
evidence_refs: learning:learn:fc11ce469959
created_at: 2026-12-20T22:39:27.137101+08:00
updated_at: 2026-12-20T22:39:27.137101+08:00
---
## Trigger
用户要求向『相关会话/负责方』发送推进信息（催办 Owner 依赖、请求签发、澄清通道），而依赖 Task/Goal 已被本会话水合，协调注册表行或本会话 task-state 已写明其 owner 会话与活跃时间。

## Discriminator
依赖的标识链已在手即收件人已在手：Task ID 前缀/引用给出所属 Goal，registry 行给出 owner=other(session_id) 与 last 活跃时间戳；own task-state 明文写有『owner=<session> 只读不可写』。这两个当时已知事实把收件人候选空间缩到一个地址，并顺带回答『对方现在可达吗』（last 时间新鲜即活跃）。

## Short path
- 水合依赖 Task，取其 blocked_reason/acceptance 原文——未知量：要催的内容清单是什么
- 由 Task ID 前缀/own task-state/registry 行定位 owner 会话与 last 活跃——未知量：发给谁、对方是否活跃可达
- 逐项对应 blocked 原文构造推进消息，一次发送并带 wake=true——未知量：如何让对方现在就处理
- 物化『直到完成』：新增跟进 Task + 注册定时只读复核（核对方任务终态与回执），未完成则再催再挂下一轮
- 对方回执确认或依赖 Task 转 done → 停止跟进循环

## Stop conditions
- 收到对方唤醒/读取回执且依赖项终态 done 或被明确裁决关闭
- 用户改指其他收件通道/收件人：按新地址重发，不延续旧循环
- 复核发现地址失效（registry 无该 goal/会话不存在）→ 回到定位一步，此时才允许账本/事件流取证

## Verification
- 发送回执含 wake 入队或对方唤醒时间戳；消息清单逐项对应依赖 Task 的 blocked/acceptance 原文，不缩水
- 跟进 Task 与定时复核回执在场；每轮复核以对方任务状态与回执为证据，不做无信息重复催发

## Counterexamples
- 注册表与 own state 均无归属信息（只有文件、无 goal-session 绑定）→ 归属未知量未被回答，账本 grep、事件流取证是正确首步
- 用户要的是历史事实（『当时谁改的/何时发生』）而非『现在谁负责』——事件流/账本本就是权威面，不适用本方法
- 收件人被显式指定为注册表 owner 之外的第三方（Owner 本人、见证用户）→ 按指定地址发送
- registry 行可疑（last 时间很旧且与任务状态矛盾）→ 先做一次定点核对再发，不做宽扫
