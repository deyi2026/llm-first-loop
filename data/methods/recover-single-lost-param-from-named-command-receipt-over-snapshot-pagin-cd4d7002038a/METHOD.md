---
method_id: recover-single-lost-param-from-named-command-receipt-over-snapshot-pagin-cd4d7002038a
name: recover-single-lost-param-from-named-command-receipt-over-snapshot-paging
description: 上下文压缩后，授权步骤动作全部已知、只缺一个逐字参数（如精确 workdir）时，把它当成一次定向归档检索：用曾在正确环境中执行过的具名命令（脚本名唯一）去取它自己的历史回执（source=execute_command:command#…），回执的结构化字段（cwd/args）逐字含答案。已见文本在路径中间截断（如 '~/Pro…'）恰恰证明值存在于底层证据对象、只是展示被剪。不要先探本会话状态 store（跨 run 数据常不在其中），也不要线性翻页 last-N 大快照（目标条目在尾部，多页水合未必到达）。恢复值须由当前权威回执验证后才用于写动作。
aliases: workdir 忘了去哪查, 从旧命令回执里找 cwd, 事件流被截断怎么拿全路径, 压缩后找回上一运行的目录, 别翻工具快照大海捞参数
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2588653e-b1f6-434b-b759-7a179d213ee4:141:36740a3a1641721a7008
evidence_refs: learning:learn:78ebc6f18715
created_at: 2026-12-01T20:10:47.678444+08:00
updated_at: 2026-12-01T20:10:47.678444+08:00
---
## Trigger
历史/上下文被压缩后，下一步授权执行只缺一个过去某次具名工具调用已逐字记录过的参数（精确 workdir、绝对路径等），其余动作与契约均已知。

## Discriminator
缺失值是某具名历史命令回执中的逐字字段（cwd/参数），且该命令名具唯一区分度；同时已见的展示行在值中间被截断——说明答案在底层证据对象里。此刻归档回执是一跳可达的权威来源，而 40 条声明大快照需要尾部线性扫描。

## Short path
- 确认缺失量是单一逐字字段，且存在具名历史执行者（脚本/命令名唯一）
- 一次定向归档检索：以具名命令为 query 取 source=execute_command:command#… 的回执对象；并行的流式查询若仍截断即放弃该面，不追
- 从回执结构化字段读取完整值（如 cwd=/…/.worktrees/<分支>），立即停止恢复动作
- 仅当归档无命中或回执缺字段时，才降级到快照分页等其他恢复面（明确它是尾部扫描、成本高）
- 恢复值经当前权威回执验证（脚本自校验、提交回执 worktree/CAS 一致）后再执行授权步骤

## Stop conditions
- 归档回执给出逐字字段 → 恢复完成，进入执行，不再翻其他恢复面
- 多个回执命中且无法用授权声明（分支名/HEAD/租约绑定）消歧 → 停止并报告歧义，不盲取第一条
- 归档无命中且一页快照仍未见目标条目 → 不换措辞继续枚举，向授权方报告参数缺失

## Verification
- 下游权威回执一致：脚本执行回执的 cwd、受管提交回执的 worktree 字段与恢复值逐一相同
- 授权一致性：提交回执 old_head 与授权上下文声明 HEAD 相同（CAS 门通过），证明恢复环境即授权环境
- 回执 provenance 时间戳属于上一 Run 执行时刻，与任务叙事吻合

## Counterexamples
- 回执本身不含该字段（命令以默认 cwd 执行且未记录）→ 命中回执也答不了，应查配置或授权/租约声明的绑定
- 同名脚本在多个不同 worktree 有历史回执 → 唯一性判别失效，必须先用授权声明的绑定消歧再取值
- 缺的不是逐字记录字段而是当前语义状态（lane 版本、队列、goal 状态）→ 应查状态型工具，不做回执考古
- 时效关键场景：回执是历史事实，路径可能已迁移或删除；写动作前必须由当前回执验证，不能仅凭历史回执直接动手
