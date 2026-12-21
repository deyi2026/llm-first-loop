---
method_id: execute-contract-complete-handoff-registration-skip-background-sweeps-d61fac2c3d65
name: execute-contract-complete-handoff-registration-skip-background-sweeps
description: 跨会话收尾/登记类待办（如演进完成落账）的转达消息或暂存 handoff 条目若已自带完整契约——要调的工具、参数取值、note 策略（可为空且程序自动取用暂存 actions/evidence_refs/note）、成功后置条件（自动清除）——则调用前剩余未知量只剩两类：授权匹配（owner_session 是否等于当前会话）与前置态仍成立（exec 记录仍处待登记态）。两类都用定点核对解决后直接执行登记，再以一条命令核验后置条件。提案原文细节、全量 evidence 列表、目录枚举、对 note 中如实声明的未验证项做证据狩猎，都无法改变调用参数或 go/no-go，属无未知量搜索，应省略。hint 中『X 可为空』指空值而非可缺省键名，须对照工具 schema 的 required 机械对齐后显式传参。
aliases: 转达消息已写明怎么收尾还要不要再核实半天, 代登记前只查授权和状态够不够, 暂存条目自带调用配方直接执行, 别替暂存说明自认未验证的部分做证据狩猎, 收尾登记前背景重建纯属多余吗, 跨会话帮忙收尾的最小核对清单
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:ed47796f-e426-4dac-947a-6f6893fa534e:905:167f5665999041061c49
evidence_refs: learning:learn:33c9afc18aad
created_at: 2026-12-19T18:04:27.210737+08:00
updated_at: 2026-12-19T18:04:27.210737+08:00
---
## Trigger
他会话转达/暂存条目要求本会话完成一项登记收尾（如调用登记工具把 executing 置为 executed），且转达文本或条目 consume_hint 已写明工具名、参数取值、note 策略与登记成功后自动清除的行为。

## Discriminator
读取暂存条目当时已可见的三件事：(1) consume_hint 给出完整调用契约与自动取用/自动清除后置条件；(2) 条目 owner_session 字段与转达消息、协调状态回执的 self 字段一致（授权门通过）；(3) 按 id 精确检索执行记录命中且仍处 executing/unverified（前置态门通过）。契约完整性加两门通过，把动作空间从『重建并核实整条演进』压成『一次调用+一次后置核验』；此后任何背景重建都不再解决剩余未知量。

## Short path
- 读暂存 handoff 条目：取契约（工具、参数、note 策略）、owner_session、记录 id、暂存 note。
- 授权门（定点）：比对条目 owner_session 与当前会话 id（转达消息/协调状态回执的 self 字段）。
- 前置态门（定点）：按 id 精确检索执行/账本记录，确认仍处待登记态且未被他人收尾。
- （可选一条）对暂存 note 引用的落账 commit 做存在性核对——这是『登记前读单据+delta 比对』的最小形式，保证自己 note 的如实性。
- 取工具 schema，把 hint 的自然语言参数说明与 required 机械对齐（『可为空』→显式传空值或如实摘要），直接调用登记。
- 一条命令核验后置条件（暂存条目已清除、记录已变 executed），如实汇报后停止。

## Stop conditions
- 登记回执成功、状态变 executed、暂存条目已自动清除 → 完成，停止。
- owner_session 与当前会话不一致 → 不调用，向用户转报真正归属。
- 记录已非待登记态（已被他人收尾或已撤销）→ 不重复登记，报告现状即止。
- 转达/条目缺工具名或参数取值（契约不完整）→ 本方法不适用，转入常规发现流程。

## Verification
- 登记回执成功且新增落账记录带非空完成时间戳。
- 暂存目录/条目已清除（对应文件消失或目录为空）。
- 最终 note 如实转述：暂存自述中已验证项与显式声明的未验证项都不得夸大，也不替其补造证据。

## Counterexamples
- 转达只说『帮我把这条收尾』而无工具名/参数——契约不完整，需先在权威面（条目所在审计目录、工具 schema）发现登记方式，此时宽检索合理。
- 条目 owner_session 指向其他会话——即使契约完整也不得代登记，只转达。
- 收尾动作是受保护/不可逆操作（push、全量测试、部署、删除）——契约完整也不套用，须走对应准入与审查门。
- 暂存 note 的关键断言与账本/仓库实况矛盾（如引用 commit 不存在）——先停下呈报差异，不得按原样落账。
