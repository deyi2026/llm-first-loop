---
method_id: pre-read-operator-materializer-cleanup-before-formal-protected-update-ca46a7e94911
name: pre-read-operator-materializer-cleanup-before-formal-protected-update
description: 受管正式操作（update/物化/重建类）执行前，若目标路径家族中已存在必须保留的工件（证据、或仍被 desired 引用），先读操作自身的物化/清理源码分支。当存在按注册/合规身份分叉的静默删除兜底、且要保留的路径恰属被删类时，在执行前用零删除搬移满足保留约束，再按源码读出的条件重建合规工件并单次正式提交。防止『按任务书字面执行→保留物被工具自清理静默删除→不可恢复』。
aliases: 正式更新前先看物化逻辑会不会删目录, 要保留的工件被部署流程静默清掉, bogus 目录 rmtree 兜底, 复用分支把独立clone误判成合规release, 证据目录先搬走再update, 部署副作用预读源码
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:321:d01ab2d81e57717a3220
evidence_refs: learning:learn:01ea9266322a
created_at: 2026-12-09T07:52:29.985766+08:00
updated_at: 2026-12-09T07:52:29.985766+08:00
---
## Trigger
一个正式受管操作即将物化/重建某目标路径，且该路径家族中存在一个必须保留的既有工件（证据或仍被 desired 引用），其形态不符合操作的新合规要求；任务书同时禁止事后补救式删除或绕过校验。

## Discriminator
操作自身源码的物化分支显示：不符合注册/合规身份的既有路径会走静默删除兜底（如对非注册 worktree 的目录 rmtree），而你要保留的那个路径正被判为该类——即『保留约束』与『工具自清理』正面冲突，且删除发生在正式操作内部、无回执提示。

## Short path
- 读失败/拒绝回执与日志，定位到执行门的具体检查行（未知量：为何被拒）
- 读执行门与物化器源码，列出接受条件及对已存在路径的处置分支（未知量：这次正式操作会动哪些目录）
- 对必须保留的既有路径做分类：是否落在删除兜底覆盖的类
- 若是：先零删除 mv 到不冲突的证据/保留路径，核对字节完整，再做正式操作
- 按源码读出的条件在新路径重建合规工件（同仓 worktree、HEAD 精确、干净态；产物字节复用并过官方绑定校验）
- 一次正式提交（携带 expected_generation），核回执与门状态后停止

## Stop conditions
- 保留路径已完好搬移，正式操作回执 accepted 且 generation 恰为 expected+1，门只剩预期的等待项 → 停止，物理执行交给既有两阶段机制
- 源码显示没有任何删除分支覆盖该路径 → 不搬移，直接执行
- 实现不可读且无 dry-run → 不盲执行，先用复制式备份取得等价保障

## Verification
- 搬移前后大小/hash 一致，全程零删除
- 新路径逐项通过从源码读出的检查（common-dir 相等、HEAD 精确匹配、porcelain 干净）
- 复用产物过官方校验函数，绑定 hash 与 desired 绑定逐字节一致
- 正式操作完成后证据路径仍存在，回执无 identity 类拒绝

## Counterexamples
- 物化逻辑纯增量、源码中没有任何删除分支覆盖该路径：搬移是多余仪式，直接执行
- 必须保留的路径不在该操作的写入/清理家族内（操作从不触碰）：无需任何保护动作
- 工具提供显式 preserve/排除参数：用参数满足约束，不搬移
- 原地可低成本合规化且无数据风险（如就地登记为注册 worktree）：原地修复优先于搬移
- 闭源远端操作器实现不可读：本方法失效，退回文档/dry-run/复制备份
