---
method_id: derive-transition-ordering-from-runtime-single-active-invariant-93f73a5ec0db
name: derive-transition-ordering-from-runtime-single-active-invariant
description: 为 fail-closed 签发/授权器（租约/凭证类）新增续签、重签或恢复类状态转移入口时，先读运行时消费者对工件的接受规则（如拒绝同一 session 多个并发生效候选、忽略 revoked/expired），用这条不变量推导转移的唯一安全序：successor 先落盘到不可发现位置→durable 撤销 prior→最后发布 binding，使任意崩溃点只降级为无权威（fail-closed）而并发双签不可达；复用既有 CAS 原语与锁内重校验防 TOCTOU，并配套 revoked/expired/伪造签名等正反例测试。
aliases: 续签先撤销还是先签发, 两个租约同时生效不可达的排序, runtime拒绝并发生效候选怎么设计重签, fail-closed续签崩溃安全序, successor先落盘再撤销旧租约, 重签入口动手前先读消费端校验规则
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:1523:519db73089623a8a78ae
evidence_refs: learning:learn:861eada538db
created_at: 2026-12-07T07:52:21.887300+08:00
updated_at: 2026-12-07T07:52:21.887300+08:00
---
## Trigger
任务要求为 fail-closed 签发/授权器实现正式续签/重签/恢复入口（把影子层纯计划接成真实签发），且该系统运行时对同一 session/主体强制『至多一个并发生效候选』类不变量，用户点名要消除类似 authority_no_active_lease 的历史事故。

## Discriminator
动手写实现之前，签发器源码编排段里已可读出消费者接受规则与原语语义：『runtime ignores revoked/expired leases and refuses multiple concurrently active candidates』、一次性消费凭 O_EXCL 即 CAS、撤销靠 durable rename。这条当时已知事实把『续签该按什么顺序做』的候选空间（先签后撤/先撤后签/原子交换…）直接缩成唯一安全序，无需再查其他实现范例。

## Short path
- 一次结构 grep 锚定签发链三段：schema 构造、签发编排、恢复判定/计划落点，不全文通读
- 定向读编排段，逐字抄录消费者不变量与 CAS 原语语义，当场由不变量推导续签排序约束
- 按推导序实现：successor 先写入不可发现位置→锁内重校验防 TOCTOU→durable revoke prior→发布 binding；恢复入口复用 pure plan 作单一裁决点，按 approval/请求合同字段决定复用还是新构造
- 复用既有原子原语（O_EXCL 创建、durable rename、审计钩子），main CLI 零改动、密钥注入式
- 补正反例测试（revoked 拒续/expired 拒续/伪造签名/state 不匹配/续签后 discover 仅见 successor）后一次全量回归，受管提交并报 SHA

## Stop conditions
- 消费者不变量已抄录且安全序推导完成→停止继续阅读源码，直接进入实现
- 全量测试通过、提交回执与 lane head SHA 一致、交付物是真实入口而非纯计划/默认关闭空壳→本批收口

## Verification
- 正反例测试证明不变量两端：续签后运行时发现面只见 successor；revoked/expired/伪造签名一律 HOLD；在各崩溃点注入后系统均停在 fail-closed 而非并发双签
- main CLI 与已安装面字节级零改动，提交仅含声明 paths，回执 SHA 与登记 head 一致

## Counterexamples
- 消费者设计上本就允许并发多租约并行生效（无单一生效不变量）→ 无排序约束，各签各的即可，本方法的特殊排序是多余复杂度
- 消费者接受规则不可从源码/文档读出（闭源或行为未文档化）→ 需先用探针实验建立行为事实，不能靠源码注释推导
- 任务是修复既有续签路径的缺陷而非新增入口→判别源应是失败回执与调用 trace，不是不变量注释
- 变更对象无运行时消费者强制不变量（纯计划、文档、配置草稿）→ 谈不上崩溃安全序，不适用
