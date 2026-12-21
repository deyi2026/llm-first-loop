---
method_id: owner-gated-blockers-bounded-recheck-then-blocked-cancel-dead-push-timer-bb7693a6095e
name: owner-gated-blockers-bounded-recheck-then-blocked-cancel-dead-push-timers
description: 有界自主接续 run 开局，durable 状态已把 Goal 剩余阻塞逐项归类为外部主体动作（需 root 安装、持钥见证签发、Owner 二选一裁决），且上次跨会话推进回执已 resolved、对方明示在等 Owner：此时本 run 无可自主推进面，角色从『推进者』坍缩为『复核+收口者』。合法工作集只有三件事：(1) 对每个被点名的依赖事实做一次定点读取复核（任务 status/updated、精确路径回执、安装 sha、leases/witness 目录存在性），禁止扩散成目录/历史事件流宽枚举（全树 find/ls、翻数月前账本——其内容不会进入结论）；(2) 把自身推进任务与 Goal 如实置 blocked，逐项写明解除条件与证据路径，不虚报 complete；(3) 逐个审查待触发定时器的消息前提：『仍 blocked→再推进一次』在推进已无新信息时前提已死，应取消；真实时间型触发（如 72h 窗口到点）保留。
aliases: help_request 已回执还要不要再催一次, 对方让我等 Owner 时该不该继续推, 定时跟进提醒什么时候该取消, 自主 run 无事可做怎么收尾, goal 卡在外部动作上如何如实转阻塞, blocked 解除条件怎么写清楚
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:576:c7d412d6c9700c989837
evidence_refs: learning:learn:528aab7e68b3
created_at: 2026-12-20T23:06:54.370198+08:00
updated_at: 2026-12-20T23:06:54.370198+08:00
---
## Trigger
自主接续 run 开局读到的 durable 状态记录同时给出：剩余阻塞逐项为外部主体动作（所需能力本会话均不具备）＋上次推进已有 resolved 回执且明示『不要再发无新信息的推进、对方在等 Owner』。

## Discriminator
两个当时可见事实的组合：① blocked_reason/状态记录逐项列出剩余动作所需能力均为本会话不具备（root 安装、签信封需私钥、Owner A/B 裁决），即依赖图上无任何一条边可由本会话推进；② 上次推进的回执已进 done（resolved），状态记录明示对方已接手、在等 Owner。两者同时成立 ⇒ 本次 run 唯一合法产出是『复核一遍+形式化 blocked+处置定时器』；目录/账本宽枚举和再次推送都是扩散而非缩小未知量。

## Short path
- 标准引导读取一次（任务状态/goal/frontier/自主授权/协调视图），确认 durable 记录的『剩余=外部主体动作』分类仍适用
- 对每个被点名依赖做一次定点核验，每个读取对应一个具名未知量：前序任务 status/updated、精确路径回执、已装组件 sha、witness/leases 目录存在性
- 全部未变 → 自身推进任务置 blocked，解除条件逐项具名（哪个外部动作解锁哪一项、证据落盘在哪）
- 处置定时器：读其消息前提，『仍未完成→再推进』且已无新信息 → 取消并留回执；时间型观察触发 → 保留
- checkpoint + Goal 置 blocked（列全依赖、版本递增），结束 run；不重放已结算调用

## Stop conditions
- 复核发现任一被点名外部动作已完成（lease 记录出现、安装 sha 更新、前序任务状态变化）→ 脱离本方法，改走『带新事实推进/记 done』分支
- 存在本会话可自主完成且验收要求的准备项 → 先完成该项再谈 blocked
- 上次推进回执仍 pending 未 resolved → 推进循环前提仍成立，保留跟进，本方法不适用
- 全部依赖事实已核验、blocked 与解除条件落账、定时器处置各有回执 → 停止，不继续扩展核验

## Verification
- blocked_reason 中每个剩余外部动作都有具名解除条件与证据路径（指向交接/操作文档的对应分节）
- 定时器取消与保留各有回执和理由：取消者引用 resolved 回执+等 Owner 事实；保留者引用真实未来触发点
- Goal 终态只读回读：blocked、版本递增、依赖清单完整；evidence_required 任务未补证前绝不报 complete

## Counterexamples
- 复核发现外部动作已推进（leases 目录出现目标 Task 记录、安装 sha 已更新）→ 判别事实改变，应带新事实推进或收 done，不能照套 blocked 收口
- 上次推进刚发出、尚无 resolved 回执 → 『仍未完成→再推』的循环前提仍活，保留定时器才是正确行为
- durable 记录未给出依赖归属/能力分类（没有『剩余均为 Owner 动作』类断言）→ 判别事实缺失，先做归属与能力发现（注册表/账本检索才是合法首步）
- 定时器是时间型观察义务（长窗口稳定性到点复核、采样接续）而非『再推进』→ 必须保留，不在取消范围
