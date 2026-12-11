---
method_id: real-entry-proof-relax-only-environment-preconditions-keep-chain-logic-r-0513649031c0
name: real-entry-proof-relax-only-environment-preconditions-keep-chain-logic-real
description: 要求证明 fail-closed 特权链（候选签发→运行时消费）实际可达而会话缺生产信任根/安装特权时，先从入口签名与 CLI 层职责注释把前提二分：链路逻辑前提（key/eddsa/now 注入、签名、状态对账、binding 遍历）与环境特权前提（已安装信任根、安装检查、文件属主）。只在环境侧做显式放宽（临时信任根/密钥路径），放宽清单逐条写进 docstring/测试名；链路逻辑一律真实运行，并把消费端 fail-closed 裁决（revoked 跳过、双 active HOLD、身份 verbatim）作为可达性的断言对象。产出=一次定向真实入口运行+放宽声明清单，而非 mock 证据或口头“已接线”。
aliases: 没有生产特权怎么验证签发链, 真实入口端到端证明, 测试里哪些前提可以放宽, 临时信任根跑真实签发, 定向可达性验证
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:2366:dadf24ea1976564d109b
evidence_refs: learning:learn:fa50c9a7cca6
created_at: 2026-12-07T10:31:06.224981+08:00
updated_at: 2026-12-07T10:31:06.224981+08:00
---
## Trigger
任务要求以定向真实入口证明特权/信任根链路（候选签发→运行时消费）端到端实际可达，但当前会话没有生产信任根或 OS 安装特权。

## Discriminator
入口代码结构本身已把前提分区：签发核心以 key/eddsa/now 显式参数注入、信任根加载被隔离在 CLI 层（注释明示“该层只加载受信密钥”+独立安装检查）、既有测试已有 tmp 信任根注入先例——说明真实入口可在无生产特权的会话内运行，可放宽的只有环境特权项，链路逻辑不可放宽。

## Short path
- 读入口函数签名与 CLI 装载段，列出全部前置并逐项标注 environment-privilege / chain-logic
- 只对 environment 项设计显式放宽（tmp 信任根、密钥与路径、属主），逐条写入 docstring/测试名
- 运行真实链路：真实签发出 successor 文档，同一测试根内的真实消费端加载并裁决
- 断言消费端关键裁决（revoked 跳过、多 binding ambiguous HOLD、身份/scope verbatim、revision 递进）
- 回执中并列“保持真实运行的环节”与“放宽清单”，共同构成可达性证明

## Stop conditions
- 真实运行已产出任务要求的消费端裁决/回执，可达性已被证明
- 发现任何 chain-logic 前提也需放宽或伪造才能跑通 ⇒ 证明不成立，停止并如实报告阻塞，不降级为 mock 证据
- 被验证对象本身是生产信任根/密钥保管 ⇒ 本会话无法证明，转 Owner/已安装入口路径

## Verification
- 清点真实执行的链路环节数（签名验证、状态对账、binding 遍历等），放宽项只允许出现在环境侧
- 每条放宽都有显式声明，且能说明其不影响被断言的裁决语义
- 消费端裁决与生产代码的 fail-closed 规则一致（对照源码而非测试桩）

## Counterexamples
- 验证目标就是生产信任根本身（密钥保管、安装产物完整性）时，放宽信任根等于没有验证——必须走真实安装入口或 Owner 路径，不能在本会话自证
- chain-logic 前提缺失（如真实 prior 租约文档、受保护账本不存在）时不得伪造输入补齐跑通；正确产出是 HOLD 或如实缺项报告
- 需求只是纯函数级性质（解析、键归一、参数校验）时，不必端到端真实入口，直接单测该性质即可
