---
method_id: scope-failure-conclusions-to-their-execution-face-probe-untested-face-fi-63ce6088257e
name: scope-failure-conclusions-to-their-execution-face-probe-untested-face-first
description: 一条错误观测只对产生它的执行面成立。当『无写面/通道死锁/全链阻塞』类在案结论是从沙箱 shell 的 EPERM 外推到其他执行面（lane_update、help、escalation 等受管工具进程）时，不把它当全局真值：先读回执横幅声明的保护边界，再找同一目标被成功写入过的反例（账本 last_activity、版本推进），然后对疑面做一次最小定点探针。探针成功→整条阻塞链与为它准备的救济分支（提权/等待回收/循环死锁推论）一并解散；探针同类失败→阻塞按面类别成立，转入改道交付。
aliases: 沙箱拒写不等于工具面拒写, EPERM 只在出错那个面上算数, 死锁结论先拿探针验伪再信, 无写面误判解除阻塞, 换面重试一次写探针
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a9b5778e-4414-47cb-966f-b4616f7316fb:1277:955e8f9bcd6f16b85d69
evidence_refs: learning:learn:ccf7c8814747
created_at: 2026-11-29T15:25:55.873731+08:00
updated_at: 2026-11-29T15:25:55.873731+08:00
---
## Trigger
续跑或受阻会话中，在案结论形如『目标目录无写面/请求通道循环死锁/合并链全堵』，而其证据只是一次 shell 沙箱内的 EPERM/失败，且被它封锁的通道（账本写、help、升级请求等）实际运行在其他执行面的受管工具进程上

## Discriminator
当时已可见的三条事实：①每条回执横幅都声明写保护的归属面（作用于 sandbox-exec、trusted host 保留写面）；②同一目标存在成功写反例——lane 账本 last_activity=19:37、版本号由本会话推进，说明写面在工具侧本是通的；③携带 EPERM 结论的旧状态自己写明『权限位正常、非策略面』，提示这是面边界伪影而非策略拒绝

## Short path
- 把阻塞结论降级为『某执行面上的单点观测』假设，列出它顺带封锁了哪些其他面的通道
- 读横幅边界声明，并在账本/回执中检索同一目标的成功写反例
- 对疑面做一次最小定点探针（轻量账本写或 help resolve 类动作），同时不为假阻塞准备提权/等待回收等救济分支
- 探针成功回执→解散阻塞链、修正在案结论、回到原链路下一动作
- 探针同类失败→按面类别确认阻塞，改走与本面无关的独立通道

## Stop conditions
- 疑面探针返回成功回执（账本版本号/状态字段推进）→ 阻塞解除，立即停止对该阻塞的一切进一步动作
- 探针返回同类 EPERM 且横幅同时宣告该面降级 → 面类别阻塞成立，改道，不再换姿势重试
- 查明拒绝来自策略面（权限位异常、owner 不符、write scope 显式受限）→ 不是面伪影，转权限/策略路径处理

## Verification
- 解除动作须由其自身成功回执证明（账本版本号/状态落盘可见变化）
- 解除后在 task_state 修正在案结论，并复查下游『死锁/全堵』推论是否随之解散，不留残余阻塞项

## Counterexamples
- 横幅本身宣告工具面降级且原子写工具首次 EPERM（Errno 1）——此时面类别阻塞直接成立，立即改道独立交付通道，勿再消耗探针
- 拒绝来自策略面：权限位异常、owner 不匹配、write scope 被显式收窄——换面探针同样会失败，应走权限治理路径
- 同一目标的成功写来自权限不同的其他会话/进程——对本面不构成反例，仍需本面探针确认
- 被封锁通道确实与报错面同面运行（同一沙箱内）——结论未越面，本方法无对象可纠正
