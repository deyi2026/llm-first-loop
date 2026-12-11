---
method_id: signed-store-test-fixture-mint-via-real-api-not-file-injection-e061c4844482
name: signed-store-test-fixture-mint-via-real-api-not-file-injection
description: 对带防篡改签名链的持久化 store（迁移 API 铸造 HMAC/签名、消费端 fail-closed 验签）写测试时，『直改 store 文件字段』既补不了创建后缺失的绑定字段、也模拟不出迁移终态：绕过铸造 API 的任何写入都产生验签必败的记录。改测试前先跑一次最小探针定位失败相位（迁移 API 返回/reason＋记录验签标志 vs 消费端具名拒绝码）；确认是签名链后，把夹具重构为正规链：创建时经官方登记 API 写齐签名覆盖范围内的全部字段，再调用真实迁移 API 铸造终态。注入路线在动手前即可被这一设计事实整体否定，省去改→跑→败→再诊断的循环。
aliases: 直改 json 造不出合法已审批状态, 签名对不上测试数据被拦, 审批单测怎么绕过 decide, 篡改审计文件后 resume 不认账, 先探针再改测试夹具
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:5080:16004f4da85ebe6d97de
evidence_refs: learning:learn:afb1f5546776
created_at: 2026-12-01T18:05:09.604411+08:00
updated_at: 2026-12-01T18:05:09.604411+08:00
---
## Trigger
测试夹具要为带 HMAC/签名防篡改机制的持久化 store 构造『迁移已完成』的合法终态（如审批已通过），而现有夹具或拟议改法在 store.create 之后直接改持久化文件字段——无论是补绑定字段还是绕过迁移 API 直接注入终态——导致下游 fail-closed 验签把记录拦下（具名 held/reject 码，而非记录缺失）。

## Discriminator
动手前已可见的设计事实：迁移 API 铸造签名、消费链 fail-closed 验签（失败回执是具名拒绝码而非 not-found；改法注释里自己已写明该 API 做『HMAC 铸造/验签』）。由此可即时推断：签名本身是持久真值的一部分，『等价写入字段』并不等价——创建后的任何外部注入必然验签失败，与注入的字段值多么正确无关。

## Short path
- 先跑一次最小探针解决唯一未知量『失败相位』：临时目录新建 store，复刻夹具的创建+注入步骤，调真实迁移 API 并打印返回值/reason、验签标志（如 _sig_unverified）、待续计数
- 探针若显示迁移 API 返回 None 且记录带验签失败标志 → 判定『创建后外部注入』整类模拟方案不可行，不再尝试改字段值或绕过该 API
- 把夹具重构为正规链：创建时通过官方受管登记 API 将绑定/依赖字段写进签名覆盖范围，再调用真实迁移 API 铸造合法终态
- 跑目标测试文件；全绿即停，仍失败则按新回执的具名 reason 定位，不回退到注入

## Stop conditions
- 探针已定位失败相位（铸造端：迁移 API 返回 None/验签标志置位；消费端：具名拒绝码），足以选择修复方向
- 夹具改走真实铸造链后目标测试全绿
- 确认 store 无验签机制、字段即真值 → 注入模拟可行，本方法不适用

## Verification
- 探针回执明确区分铸造端失败（迁移 API 返回值与记录验签标志）与消费端失败（具名 held/reject 码）
- 最终通过的测试里，迁移终态记录可追溯到『官方登记＋真实迁移 API 铸造』，而非文件级字段注入
- 正规登记 API 在单测环境可调用，且签名覆盖范围内的全部必需字段在创建时写齐

## Counterexamples
- store 是普通 JSON/状态文件，无签名或验签机制，字段即真值——直改字段是合法且更短的夹具手段
- 失败确为字段值错误（时间戳过期、绑定 id 拼错）而非签名链——修字段值即可，无需重构夹具
- 迁移 API 需真实外部参与方（人工审批）无法在单测调用，但可用测试专用铸造密钥/helper——用测试专用铸造而非字段注入
