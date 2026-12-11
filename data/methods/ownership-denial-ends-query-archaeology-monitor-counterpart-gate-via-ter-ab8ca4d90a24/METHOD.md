---
method_id: ownership-denial-ends-query-archaeology-monitor-counterpart-gate-via-ter-ab8ca4d90a24
name: ownership-denial-ends-query-archaeology-monitor-counterpart-gate-via-terminal-markers
description: 需要持续盯守一个由另一会话/终端拥有的长跑门禁或独审时：对其 child 的状态查询若返回带所有权原因的拒绝（如 review_child_not_owned），这就是对『记录归谁』的终局回答；children=0 同时证明自己没有重复审查在跑。不要再进事件流/记录检索考据本 run 的 spawn 轨迹——那些面不可能含对方 run 的回执。改为轮询双方约定的落盘面（receipt+wrapper），单次等待不超过已知上限。完成与否只认终态标记：receipt 存在但 0 字节=未落；非空但缺终局通过行/EXIT=0，或 wrapper 出现 SIGTERM/Terminated=被截断，均不构成 PASS。被已知时长上限截断时保全现场（staged/receipt 原样），如实报告非 PASS，把重发射交给无上限通道，正式资格与回执仍等 owner 出具；落盘证据只是旁证。
aliases: 盯别人会话跑的门禁, 子代理不是我查不了状态, 回执文件是空的算不算过, 门禁跑到一半被超时杀掉, 别翻事件流找旧轨迹
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1804:3df76eff16630f1d03f4
evidence_refs: learning:learn:bbb15b84c808
created_at: 2026-11-29T08:30:38.266707+08:00
updated_at: 2026-11-29T08:30:38.266707+08:00
---
## Trigger
我被要求继续/盯守由另一会话拥有的长跑门禁或独立审查；对其子代理的资格/状态查询返回拒绝且回执 reason 明确命名所有权（如 review_child_not_owned），或 coordination 显示 children=0。

## Discriminator
拒绝回执的 reason 本身就是所有权判定，且在查询时刻即可用：它把『审查状态从哪里获得』缩到两个唯一来源——owner 的正式回执、双方约定的落盘 receipt/wrapper；这一事实足以终止一切事件流/记录检索式的 spawn 轨迹考据，同理用户预告的时长上限使『SIGTERM+缺 EXIT 标记』成为截断判据。

## Short path
- 把带所有权原因的拒绝当终局答案：该审查归对方所有，我方查询面不再碰；不重复启动、不代查
- 定位双方约定的落盘面（receipt 路径 + wrapper 日志），以不超过已知单次上限的有界等待轮询
- receipt 为空文件 → 门禁未完成，继续等待，期间不宣称 PASS
- receipt 非空仍须核终态标记：缺通过终行/EXIT=0 或 wrapper 出现 SIGTERM/Terminated → 判为被截断，不是 PASS
- 截断时保全现场（staged 与 receipt 原样），如实回执，把重发射交给无上限通道；资格与正式结论等 owner 出具

## Stop conditions
- receipt 出现含 HEAD/tree 绑定的终局通过标记 → 停止轮询并报告
- 已判定截断/非 PASS、完成如实报告并保全现场 → 停止
- owner 正式回执到达 → 落盘证据降级为旁证

## Verification
- 任何 PASS 主张前：终局通过行/EXIT 标记存在，且 wrapper 无终止信号
- git HEAD/树与预期绑定一致才认定产生了提交
- 确认我名下 children=0 以排除自己重复审查在跑

## Counterexamples
- 查询失败源于认证/参数错误而非所有权拒绝 → 先修调用再查，不是终止查询路径
- 对方门禁产物落在我可读的归档且带完整结论行（✅/PASS+绑定）→ 直接读归档下结论，无需逐轮轮询等待
- children>0 且确有我名下运行中的子代理 → 走我方子代理正常回执通道，与所有权拒绝场景无关
- run 以 nohup/后台方式脱离单命令时长约束 → SIGTERM 截断判据不成立，须另找退出判据
