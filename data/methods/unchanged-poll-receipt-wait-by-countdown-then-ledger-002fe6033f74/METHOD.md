---
method_id: unchanged-poll-receipt-wait-by-countdown-then-ledger-002fe6033f74
name: unchanged-poll-receipt-wait-by-countdown-then-ledger
description: 轮询异步门禁/子代理 status 等终态时，若本轮非终态回执的判别字段（qualification/reason/state）与上一轮逐字相同，这份回执的增量信息只剩倒计时。此时不要按固定短间隔原样重发同一探测：按回执自带的 remaining_seconds/deadline/estimated 推导下一次等待跨度（优先绑定终态唤醒，否则等到跨过预计完成点再探测），并在首次确认非终态后立即把已核事实/证据引用/未决/下一步写入账本，使后续轮询是账本恢复而非重复探索。与『次数预算+原样重发』类合同的方法互补：那里合同规定了重发节奏，本方法适用于合同把节奏留给执行者、回执提供时间预算的情形。
aliases: status一直pending别连发, 轮询回执没变化该等多久, 按剩余秒数定下次唤醒, 审查子代理等待节奏, 别重复探索先落账
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:cce6e0b3-c0fb-4140-b387-394752d7ec7c:1:a2e3f6f55db7daf9d57a
evidence_refs: learning:learn:0ae0460aa030
created_at: 2026-12-19T10:42:47.585902+08:00
updated_at: 2026-12-19T10:42:47.585902+08:00
---
## Trigger
需轮询异步审查/子代理 status 至终态；收到非终态回执，且其判别字段与上一轮完全一致，同时回执暴露 remaining_seconds、deadline、estimated 等时间预算字段

## Discriminator
判别字段逐字未变（如 qualification=pending、reason=review_still_running）＋ remaining_seconds 远大于单次探测粒度（本集 ~440s vs 每次30s，而全程预估仅 ~236s）——在第二次原样重发之前，首个 pending 回执已可见这一事实，足以判定短期内重发不可能产生新信息（knowledge-at-time 成立，无需事后倒推）

## Short path
- 受理后先读 waiting_protocol 与 review_budget（estimated/deadline），确定唯一核验入口与时间预算
- status(wait_seconds=30) 探测一次；非终态回执一到即落账：已核事实+证据引用+未决（等待终态）+下一步
- 由回执倒计时推导等待跨度：优先绑定终态唤醒；否则普通 wait 至约跨过预计完成点（受 deadline 减裕量约束），wait 返回后立即 status 核验
- status 返回终态 qualification 后，核对 candidate_sha256/指纹与受理回执一致，再读 subagent_result 取明细
- list_evidence 取证据引用，回报后停止

## Stop conditions
- status 返回终态 qualification（裁决字段已定）→ 停止轮询，转入读取明细
- 账本已记录唯一未决=等待终态，且判别字段逐字未变、下一探测点未到 → 不再重发同一探测

## Verification
- 每次非终态回执后逐字对比判别字段与上一轮是否一致；仅一致才启用倒计时等待策略，字段一变立即按新事实行动
- 终态回执的 candidate_sha256/指纹与受理回执一致；账本含已核事实+引用+未决+下一步

## Counterexamples
- 任务书/回执以『等待参数＋次数上限』定义轮询预算并规定原样重发（如按次数计数的阻塞等待合同）→ 按该合同立即重发是正确动作，不套倒计时缩放
- 回执判别字段发生变化（reason 改变、出现新状态、唤醒绑定终态事件）→ 立即按新事实行动，不得继续等待
- remaining_seconds 已接近 0 或已超过预估完成点（临近 deadline）→ 短间隔探测合理，终态随时可达
- 等待协议明文固定节奏（如『每30s查一次直至完成』）→ 显式合同优先于本方法
