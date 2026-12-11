---
method_id: relocate-crossrun-instance-flag-to-existing-session-bucket-via-property--283a988a0dbf
name: relocate-crossrun-instance-flag-to-existing-session-bucket-via-property-bridge
description: 共享宿主/engine 实例上的 fail-closed 或一次性标志位出现跨 run、跨并行会话残留时，不要在共享 self 上撒生命周期 reset 掩盖问题：先一次精确搜索列出该标志全部读写点并确认访问是否都经同一属性名；若代码库已有按会话/run 分桶的状态容器（且有『服务经桶对象通信、禁直写实例属性』的文档化规则），就把字段落进桶、在宿主上加同名 property/setter 桥接使旧读写点零改动，桶不可解析时保留实例级 fail-closed 回退，并在既有 per-run 重置点归零。用 RED→GREEN 断言三条不变量：同 run 真实失败仍拦截、并行单元不串台、下一 run 从零开始。
aliases: 串台标志位怎么换状态宿主, 并行会话互相污染的残留状态, 不动调用点迁移实例属性, 每 run 该重置的标志放错位置, 会话级状态泄漏到别的会话, 跨 run 没清零的 fail-closed 标记
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:5068:e2713f6f84e3eebb815d
evidence_refs: learning:learn:12acef3c5828
created_at: 2026-12-06T19:40:29.549841+08:00
updated_at: 2026-12-06T19:40:29.549841+08:00
---
## Trigger
支持多会话/多 run 并发的宿主类把本应 run 局部的标志位存成普通实例属性，出现跨 run 残留或并行会话串台缺陷；写入点分散在多个 service 模块并统一经 self._host.<flag> 形式访问。

## Discriminator
代码库当时已存在按 session_id 分桶、生命周期与该事实匹配的状态管理器（其头部明示：跨会话并发 run 不共享、服务组件一律经桶对象通信并禁止直写 engine 实例属性、有历史串台修复先例）；且搜索回执显示该标志所有写入点仅寥寥数处、全部经宿主同一属性名，同名 property 桥接可在不触碰任何调用点的情况下覆盖全部触点。

## Short path
- 一次精确标识符搜索列出标志全部读写点，统计写入点数量并确认访问路径是否统一经宿主同一属性名
- 读既有 per-session 状态桶管理器头部，确认桶生命周期、per-run 重置入口与状态归属规则，而非自行发明新的状态宿主
- 在桶对象新增字段；在宿主上实现同名 property/setter 委托到当前会话桶；桶不可解析时保留实例级 fail-closed 回退，不静默丢弃
- 只在既有 per-run 重置点把桶字段归零，不在共享 self 上 reset
- 先写 RED 用例（并行会话不得继承他方标志、同 run 真实失败仍 fail-closed、下一 run 归零）在未修代码上实测失败，再只跑定向测试至 GREEN

## Stop conditions
- 定向测试全绿且三条不变量（同 run fail-closed、并行不串台、跨 run 归零）均被显式断言覆盖
- 确认该标志语义本就应是进程级共享或需跨重启持久——桶是可重建内存态而非其宿主，停止迁移另行选位

## Verification
- RED 用例在未修代码上实测失败，证明用例针对真实缺陷而非断言写错
- 各 service 模块原读写行 diff 为零（桥接后无需改动任何调用点）
- 桶不可解析时的实例级回退路径仍存在，fail-closed 语义未被弱化或静默降级

## Counterexamples
- 标志语义本就是进程级全局（如全局熔断/全局关停标志）：按会话分桶会破坏其共享语义
- 系统不存在并发会话可能：run 入口一次 reset 即足够，分桶+桥接属过度工程
- 事实必须跨进程重启持久（durable）：内存桶是可重建 process state，应改落持久存储而非桶
- 读写点分散且不经统一属性名（各处直接摸实例属性、无统一桥接面）：需先统一访问面再迁移，否则桥接方案不成立
