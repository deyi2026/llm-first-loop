---
method_id: eperm-under-full-write-scope-means-environmental-block-probe-alt-ledger-b1748ddcdb5f
name: eperm-under-full-write-scope-means-environmental-block-probe-alt-ledger
description: 基础设施/账本写入工具返回 OS 权限类错误（EPERM/Errno 1，点名具体 infra 目录下的 tmp 文件），而会话权限视图显示写侧全量、无 pattern 约束、零越界尝试时，这对矛盾本身就是判别事实：限制在本会话之外（宿主沙箱），属持久环境故障，非瞬态也非会话策略问题。处置：不原样重发同一调用（权限类错误的重试无信息增量），不直接探写刚失败的路径（fail-closed 闸会同源硬阻断并浪费调用）；改用另一条已知可写的账本/通道做交叉探针定位故障范围，并把故障沉淀为 lesson；随后如实报告阻断、证据链与宿主侧修复项，登记链下游不猜 ID、不伪造回执。
aliases: 账本写不进去 Operation not permitted, 权限全量却写失败, 登记第一步被沙箱挡住, Errno 1 是不是环境问题, 换个账本探针定位写权限, fail-closed 硬阻断还要不要重试
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:611ea546-a3f7-496f-a0b9-dfd5ebdb4ae0:0:7b609db62b174c222259
evidence_refs: learning:learn:9790ded44b5f
created_at: 2026-11-27T00:07:10.023286+08:00
updated_at: 2026-11-27T00:07:10.023286+08:00
---
## Trigger
登记链/账本写入第一步（如 goal 创建）返回 PermissionError Errno 1 'Operation not permitted'，错误文本点名具体基础设施目录（如 data/audit/.goals.jsonl.*.tmp）；随后只读权限核查显示 current_write_scope=None（全量）、无 pattern、0 次越界写入。

## Discriminator
错误类别 × 权限视图的组合矛盾：权限模型说允许（scope=全量）而 OS 说拒绝（权限类 Errno 指向具体 infra 路径）⇒ 限制在本会话之外，持久且不可由重发修复；权限类错误（EPERM/EACCES）与瞬态类（timeout/锁竞争/限流/EBUSY）的类别差异，决定重试是否有信息增量。

## Short path
- 读错误回执本身：先识别错误类别（权限类 vs 瞬态类）与命名路径，不立即原样重发
- 做一次只读权限视图核查（如 verify_path_scope），确认会话写侧是否为故障源
- scope=全量 + 权限类错误同时成立 ⇒ 判定环境级持久阻断：停止对同一路径的一切重试与写探针
- 用另一条已知可写的账本/通道做交叉探针（如 save_experience）：成功即把故障定位到特定 infra 目录，同时把故障沉淀为 lesson 供宿主侧修复
- 只读确认无既有登记后，如实报告：已核实事实、故障归类证据链（EPERM 文本 + scope 全量 + 交叉探针结果）、宿主侧修复项；登记链下游步骤不猜 ID、不伪造回执，直接终止

## Stop conditions
- 权限类错误 + scope 全量同时成立：停止对失败路径的任何重试与写探针，转入定位与报告
- 交叉账本写入成功：故障已定位到特定目录，继续诊断无增益
- 闸门返回 fail-closed 硬阻断且回执点名同源：确认后不再触碰该路径
- 宿主侧恢复该目录写权限或提供可写 LFL_HOME 之前，不重发登记链

## Verification
- 报告中每条'已核实事实'都有对应回执（rev-parse、session 查询、EPERM 错误文本、scope 回执）
- 故障归类同时引用两条证据：错误类别/命名路径 + scope=全量，形成可审计矛盾
- 交叉探针的成功回执被显式引用，以排除'全局写能力损坏'假设
- 零伪造回执/ID；禁止类动作（commit/签发/push/部署）实际执行计数为 0

## Counterexamples
- 瞬态类失败（timeout、EBUSY、锁竞争、限流）：一次有界重试是正当的，本方法不适用
- scope 视图显示 pattern 明确排除目标路径：故障在会话内策略层，应走 scope 调整/会话内升级，而非归为宿主环境问题
- 交叉账本同样 EPERM：全进程写面损坏，归类应升级为'沙箱写能力整体失效'，不是单目录问题
- 写目标不是受 fail-closed 保护的核心账本（如普通工作区输出文件）：直接最小探针无风险可用来定位，'不探写失败路径'的抑制不必套用
