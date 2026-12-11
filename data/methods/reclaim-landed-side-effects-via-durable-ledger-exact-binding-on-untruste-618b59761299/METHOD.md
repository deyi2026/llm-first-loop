---
method_id: reclaim-landed-side-effects-via-durable-ledger-exact-binding-on-untruste-618b59761299
name: reclaim-landed-side-effects-via-durable-ledger-exact-binding-on-untrusted-receipt
description: 副作用型调用（签发/撤销凭据、事件落盘）的回执 not-ok 或不可信（抛异常、非 dict、issued=false、绑定不匹配）时，返回值回答不了'副作用是否已发生'——append 在回执构造前已落盘，durable 事件账本才是权威事实。正确动作：不采信回执也不据此直接 return，不重放、不新建账本、不宽撤销；用既有账本扫描读本 session 的 claims/revocations 权威事实，按复合键（session+operation+seq+idempotency key+issuer+origin generation+channel，及权威 schema/fact_source）全等绑定本次操作，只回收未消费、未撤销、属于本次操作的活凭证；事实不可读或撤销失败必须可见 fail-closed（unresolved+错误日志），单次有界，不谎报成功、不静默遗留活凭证。
aliases: 签发回执异常后凭据怎么收口, append已落盘但回执丢了, 按账本精确绑定撤销凭证, 不误撤他人operation的凭证, not ok返回后副作用回收
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:2933:e1f9f6c3e6af8dc72680
evidence_refs: learning:learn:be4c3a22178d
created_at: 2026-12-06T01:08:37.040861+08:00
updated_at: 2026-12-06T01:08:37.040861+08:00
---
## Trigger
凭据/副作用型调用的回执 not-ok 或形态异常（异常、非 dict、issued=false、错绑），需要决定'已生效的副作用如何回收'，而不是把回执当真值直接返回或放弃。

## Discriminator
签发事件的 append 先于回执构造完成持久化：回执异常≠未签发，账本内已存在权威签发事实；且账本事实与回执路径共享同一组复合绑定字段，可全等匹配把候选从'本 session 全部凭证'缩到'本次操作的活凭证'。

## Short path
- 未知量=该次签发是否已生效：把 not-ok 回执仅当触发信号，不采信其内容、不据此直接 return
- 未知量=账本里有哪些本次签发事实：用既有 scan（同 session）读 claims/revocations/continuations；读不到→unresolved，不新建账本、不重放、不启动 run
- 未知量=哪些属于本次操作：按复合绑定键+权威 schema/fact_source 全等过滤（覆盖 append 已落盘但回执异常/丢失的情形）
- 未知量=哪些可安全撤：只撤未消费、未撤销、未锚定、属于本 operation 的活凭证；已消费/已撤销/他人 operation 一律不动
- 未知量=撤不掉怎么办：撤销失败或事实不可读→status=unresolved+错误日志+有界收口（单次设上限，超出即 unresolved），不声称成功
- 调用方契约（ok/reason_code）保持不变；用真实 EventStore fixture 先 RED 后 GREEN 验证负例

## Stop conditions
- 账本确认本次操作已无未收口活凭证（全部撤销或显式 unresolved）
- 绑定字段不全或事实不可读→有界 unresolved 收口；禁止放宽成 session 级宽撤销或无界扫描/重试
- 定向回归全绿、调用方契约未变

## Verification
- append 已落盘后回执异常→活凭证被撤销（真实 fixture，非 mock 回执）
- 非 dict 回执→不抛二次异常且零误撤；非 issued→零撤销事件
- 错绑返回→仅撤本 operation，他人 operation 凭证未撤
- 撤销失败/事实不可读→durable 无撤销事件且状态 unresolved（不谎报成功）
- 成功路径与签发前拒绝→零收口动作（幂等不重放）

## Counterexamples
- 回执本身即权威、无先于回执的落盘（纯读门禁/资格判定）→按结构化判定字段处理即可，不扫账本
- 账本载荷在签发后被改、撤销是单向门→先核撤销/重签契约再动，不直接回收
- not-ok 能证明副作用从未发生（append 前已抛且无部分写入面）→无需账本收口
- 绑定字段缺失无法全等匹配→按 HOLD/unresolved 处理，不得放宽匹配范围来'多撤几个'
