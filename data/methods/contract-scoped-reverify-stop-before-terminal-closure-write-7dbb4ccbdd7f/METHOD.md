---
method_id: contract-scoped-reverify-stop-before-terminal-closure-write-7dbb4ccbdd7f
name: contract-scoped-reverify-stop-before-terminal-closure-write
description: 授权收口类任务的合同文本把事实分成『已核对』（给出具体值/ref）与『只复核』两栏。写前复核只面向『只复核』栏的未知量，每项一次具名读取落实；『已核对』栏实体是指针，不触发存储定位、目录枚举、全树 find 或账本考古。清单落实即执行合同点名的唯一终局写并回传实际回执；门的拒绝原因是把某预证项变回活未知量的唯一合法扩查入口。本集三项复核全部有回执后，仍为一条账本记录做了约 7 次定位动作（目录猜测、两级 find、receipts grep、140 项队列 dump、全库内容搜索），含 1 次超时与 1 次硬阻断，未改变任何决策输入。
aliases: 用户已核对过的结论别重复验证, 复核到哪一步才够格正式关闭, 别为一条账本记录翻遍整个仓库, 授权清单之外的动作都省掉, 预证事实只引用不再重查
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:9fd8f866-77d0-4951-8e25-686ea3761026:1099:ebb2f96d2d6305190744
evidence_refs: learning:learn:996ff943ac1d
created_at: 2026-12-01T09:05:07.477711+08:00
updated_at: 2026-12-01T09:05:07.477711+08:00
---
## Trigger
合同/授权文本显式划分『已核对』事实（附具体值或 ref）与『只复核』清单，随后要对共享账本实体发不可逆终局写（goal 收口、状态迁移类）。

## Discriminator
写前每个探查动作必须对应『只复核』清单中一个尚未落实的未知量。摩擦起点（目录猜测类 ls）之前：版本/状态已有 goal 读取 v2 active 回执、证据已有 hydration exit=0 回执与祖先验证回执、验收范围已有已 pin 的目标文件路径——三项全部落实或有具名下一跳；lane 记录在合同『已核对』栏，只是指针不是重推导目标。

## Short path
- 把合同拆成两栏：『只复核』未知量列表 vs 『已核对』指针列表
- 对每个复核未知量做一次具名读取：goal 回执（版本/状态/任务图）、hydration 指定 evidence ref、对已 pin 文件的一次关键词点查（验收点逐项在位）
- 复核结论中按指针引用『已核对』项，不为其发起任何存储定位或宽枚举
- 清单落实后立即执行合同点名的唯一终局写（带 expected_version 与真实 evidence ref），回传工具实际回执并复查
- 门拒绝时：只把拒绝原因点名的项变回活未知量，定点补读后重发

## Stop conditions
- 每个复核未知量都有权威回执，终局写回执 success 且复查显示目标状态与版本按 expected_version 推进
- 证据门拒绝或发现剩余事项：保留现状，只补做拒绝原因点名的核查并如实报告
- 出现合同未预证、而写谓词依赖的跨实体关联：退出本方法，改走写前定点 fresh read

## Verification
- 终局写回执 success + 复查回执显示状态与版本号按 expected_version 推进
- 每个复核项在结论中绑定其回执（版本、evidence 内容、验收点命中），不引用无回执断言
- 写前动作预算：每未知量 ≤1-2 次具名读取；零目录猜测、零全树枚举、零账本考古

## Counterexamples
- 合同未预证相邻实体（只说『证据支撑就收口』）：对将被引用的 lane/账本仍需写前定点 fresh read，『已核对=指针』前提不成立
- 被写实体本身在『已核对』栏：写入目标必须 fresh read 当前状态+版本，旧核对不能抵充（本集写入前也确实取回了 v2 回执）
- 门的谓词是跨实体一致性校验（如 ref↔归属↔状态 join）且预证未覆盖该 join：先落实 join 再写
- 『已核对』出自多写者账本、无版本 pin 且其后存在其他写入：按未证处理
