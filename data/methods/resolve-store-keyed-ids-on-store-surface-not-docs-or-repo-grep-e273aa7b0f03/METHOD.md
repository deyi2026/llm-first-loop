---
method_id: resolve-store-keyed-ids-on-store-surface-not-docs-or-repo-grep-e273aa7b0f03
name: resolve-store-keyed-ids-on-store-surface-not-docs-or-repo-grep
description: 要核对一个具名运行时对象（lane/goal/task 等协调账本条目）的状态与绑定时，第一个未知量是『这个 ID 属于哪个权威面』，而答案通常已在手：若早前某 store 的回执已以此类 ID 为键枚举条目并含绑定字段，就只在该 store 查询面上收窄定位（过滤、分页、有界读取 store 自身文件），不横跨 docs 检索或全库内容搜索——尤其当 store 已显示大规模且截断、其他面已显式 miss 时，换面检索只会放大成本（本集两次全库 grep 各 60s 超时）。store 面给出 branch/head_sha 等指针后，才按指针跳到 git/代码面查内容。
aliases: 全库搜索超时怎么办, lane/goal 这类 ID 在哪查, 协调账本对象按 ID 定位, 别拿文档检索找运行时对象, 先查状态回执再翻文件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:6618:604361b0d2f64e7d8f25
evidence_refs: learning:learn:bcd2d6268042
created_at: 2026-12-11T12:50:53.347534+08:00
updated_at: 2026-12-11T12:50:53.347534+08:00
---
## Trigger
需要定位/核对某具名协调对象（lane/goal/task/凭证类账本条目）的当前状态与绑定；早前回执已表明该 ID 是某持久化 store 的键（其列表回执以同前缀 ID 枚举条目，常伴随大规模条目数与截断），或该 ID 在 docs 面的检索已显式 miss。

## Discriminator
两条当时已知事实：① 某 store 状态回执已以此 ID 类为键枚举条目并含所需绑定字段（lane_id/branch/status/head_sha/verify_ref），权威面已定位且列表已显示规模巨大（187 项、截断）；② 同一 ID 在 docs 面已显式 miss。两者齐备时再向 docs/全库内容搜索换面，就是对已被回答的『在哪查』重新扩散搜索空间。

## Short path
- 未知量：该 ID 属于哪个权威面。用已持有回执判定——若某 store 的列表回执以同前缀 ID 为键枚举条目，该 store 查询面即权威面，docs/全库 grep 不再进入候选。
- 未知量：目标条目的当前状态与绑定。在已持有的 store 回执条目内直接定位；若被截断，用分页/过滤参数或有界读取 store 自身文件补齐，不更换搜索面。
- 未知量：对象携带的内容差异（如分支改动）。仅在拿到 branch/head_sha/verify_ref 等指针后，才按指针跳到 git/代码面定点核对。
- 拿到绑定并完成下游核对即停；后续一切引用溯源该 store 回执。

## Stop conditions
- store 回执或其有界补读已给出目标条目状态与全部所需绑定字段
- store 面确认该 ID 不存在——记录为失效/待办，不得转赴 docs/全库面继续寻找
- 下游所需内容差异已由 store 指针（branch/head_sha）定点取得并核对

## Verification
- 条目 ID 与目标逐字相等，绑定字段（branch/status/head_sha/base）自洽
- 所有后续使用的主键/指针均可溯源到该 store 回执，而非猜测或旁路副本
- 若曾基于截断回执下结论，必须补齐覆盖范围后再判——截断不构成不存在证据

## Counterexamples
- 目标标识符是代码符号或自由文本（不是任何已见 store 的键）→ 应走精确标识符内容搜索并按命中分布分流，本方法不适用
- 所需的是对象携带的代码/文档内容本身而非其存在性与绑定 → store 回执只提供指针，权威面是 git/代码面
- 对象权威定义确实登记在 docs 中（如设计文档显式收录该类条目）且 store 无此类目 → docs 本身就是第一面而非错误面
