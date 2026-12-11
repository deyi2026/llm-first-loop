---
method_id: terminal-gate-receipt-is-the-verdict-evidence-stop-report-spiral-82b76e659a96
name: terminal-gate-receipt-is-the-verdict-evidence-stop-report-spiral
description: 异步审查/门禁返回终态资格回执后，回执本身就是裁决的权威证据：回显的 child_id+candidate_sha256 与 PASS 结论已逐字满足任务书对身份与最终结论的要求。当任务书还要求回执里没有的字段（如阻断项分级计数）时，先做一次回执字段与要求清单的机械 diff：终态为 PASS 时『无阻断项可列』由状态语义直接蕴含，如实注记偏差即可收尾；未被回执引用的报告文件不属于该裁决的证据通道，不得为此发起『猜路径→内容搜索→文件名搜索→目录枚举』的发现螺旋。至多一次按命名约定推导的定点存在性检查，miss 即停。
aliases: PASS了还要不要读审查报告, 找不到审查报告要继续搜吗, 分级计数缺失怎么收尾, 独审通过但报告没落盘, 门禁跑完还要翻目录吗
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:5214:31ce497b4016ac6ed52f
evidence_refs: learning:learn:ace92b452daf
created_at: 2026-11-28T02:07:38.210295+08:00
updated_at: 2026-11-28T02:07:38.210295+08:00
---
## Trigger
门禁/准入类异步审查刚返回终态回执（qualification=PASS、artifact_reviewed=true、SHA 回显一致），回执中没有任何报告路径或 findings 引用，而任务书要求的某项证据字段不在回执字段里，诱惑是去文件系统『找审查报告』补证据。

## Discriminator
当时已可见的终态回执事实：不含任何报告路径/findings/工件引用字段，且 child_id+candidate_sha256 与 start 回执逐字一致、artifact_reviewed=true——回执即该裁决的完整权威证据；PASS 终态语义本身蕴含『无阻断项可列』，任务书缺失的分级计数是语义空集，而非一个需要去磁盘发现的缺口。

## Short path
- 按 start 回执自带的 waiting_protocol 轮询到终态，不改轮询方式。
- 终态回执到达后，把任务书要求的证据项与回执字段做一次机械 diff（身份、SHA、终态结论逐字比对）。
- 缺失项是分级计数且终态=PASS → 判定为语义空集，注记偏差，不发起任何文件搜索。
- 若仍需确认报告是否落盘，只做一次按 store 命名约定推导的定点读取；miss 即终止发现。
- 以回执为唯一证据出具报告并结束 Run；push/合并等下游动作留给持授权方。

## Stop conditions
- 任务书要求的全部证据字段在回执中逐字在场 → 直接引用回执收尾。
- 缺失字段被终态语义蕴含（PASS⇒无阻断项可列）→ 注记偏差后收尾。
- 一次定点存在性检查 miss、或以 child_id 精确 pattern 做文件名搜索零命中 → 该命名方案下『不存在』即为定论，停止一切进一步的搜索与目录枚举。
- 回执显式引用了报告路径/工件 → 只沿该指针读取，读完即止。

## Verification
- start 回执与终态回执的 child_id、candidate_sha256 逐字比对一致。
- artifact_reviewed=true 且 qualification 是终态（PASS/REVISE）而非 pending。
- 证据清单逐项三选一标注：回执在场 / 状态语义蕴含 / 偏差注记；出现第四种（既不在场也不被语义蕴含）→ 转 HOLD 上报，而不是继续文件发现。

## Counterexamples
- 回执或闸协议显式给出 report_path/artifact 引用时：那是明确的 provenance 边，必须沿指针取报告，本方法不适用。
- 裁决为 REVISE/FAIL：findings 清单是交付物本体而非可省略的补充，必须取得报告（此时才轮到解决 store 命名方案）。
- 契约规定 PASS 仍可携带 P2 建议项（终态语义不蕴含空集）→ 回执缺分级计数就是真缺口，应取报告或 HOLD，不能注记了事。
- 终态回执回显的 SHA 与 start 回执不一致 → 这是完整性/身份问题，走核验流程，不是『找报告』问题。
