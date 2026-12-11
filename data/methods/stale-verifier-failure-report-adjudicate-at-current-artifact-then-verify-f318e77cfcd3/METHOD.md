---
method_id: stale-verifier-failure-report-adjudicate-at-current-artifact-then-verify-f318e77cfcd3
name: stale-verifier-failure-report-adjudicate-at-current-artifact-then-verify-only
description: 续跑/交接指令携带旧的核验失败报告（闸门 exit=1、点名缺字段）要求补齐重提，而本 run 当前回执已显示同一闸门对当前 HEAD exit=0 PASS、且工件已提交并随 PR 合并。此时先对齐版本，而不是研究闸门内部逻辑或准备修复样例：对合并 SHA 上的工件做一次定点读取核对被点名字段；字段已在 → 判报告为版本过期，降级为'仅核验剩余环节'（远端 CI、部署收敛），不重复任何提交/审查。回执互相矛盾（exit=128 vs 提交已在 git log 落盘）时以持久化工件为裁决权威。
aliases: 核验器报失败但我这边实测通过, 工单让做的事已经做完了, 工件已合并还要不要补字段, 核验时间早于合并时间, git log 和回执哪个可信
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e83f2f47-51b3-492f-900e-925484bb0da5:599:61923529b24c18fd66d3
evidence_refs: learning:learn:430b4d4ed6f9
created_at: 2026-11-28T18:18:30.531838+08:00
updated_at: 2026-11-28T18:18:30.531838+08:00
---
## Trigger
交接/排队指令携带一份旧的核验失败报告（独立核验器 exit=1，点名缺 declaration_id 等字段），要求补齐并重新提交；但本轮早期回执已显示：同一闸门对当前 HEAD 工件 exit=0 PASS，且该工件 commit 已在 HEAD、PR 已 MERGED（headSha 一致）；指令本身允许'若已完成，只核对最新事实，不重复提交/审查'。

## Discriminator
两条当时已存在的独立事实共同与失败报告矛盾：(1) 同一闸门在当前 HEAD 工件上通过（exit=0）；(2) VCS/PR 终态显示该工件 commit 已被合并。二者合取蕴含失败报告只能描述已被取代的旧版本——下一个未知量不是'闸门校验逻辑是什么/如何补字段'，而是'合并 SHA 上工件中被点名字段的实际内容'，一次定点读取即可裁决。

## Short path
- 用一条组合命令绑定当前终态：git log 确认 manifest commit 是否在 HEAD、在 HEAD 上复跑闸门取 exit code、查 PR state/headSha。
- 若闸门 PASS 与已合并均与失败报告矛盾，只发一条定点读取：解析合并 SHA 上的工件 JSON，打印被点名字段的存在性与计数。
- 字段已在 → 判为版本过期，跳过一切'准备修复'类动作（闸门源码分段重读、相似 manifest 样例搜索），切换到仅核验模式。
- 列出指令中尚无当前终态回执的条目（如远端 CI 结论、统一部署收敛），并行组合查询只核验这些。
- 输出终态报告，每项标注回执来源与 SHA；全程零写入、零重复提交。

## Stop conditions
- 每个指令条目都有回执支撑的当前终态事实（合并 SHA、CI 结论、部署 generation/健康），不执行任何提交、审查或部署。
- 定点读取发现被点名字段在合并 SHA 上确实缺失 → 报告并非过期，立即切换到指令要求的补救路径（补齐并重新提交）。
- 闸门在当前 HEAD 上 exit 非零 → 报告描述的是现状，走补救而非 verify-only。

## Verification
- 对每项'缺字段'声称，以合并/HEAD SHA 上工件的实际内容判定，并成对记录闸门运行所在 SHA 与工件 SHA，证明二者指向同一版本。
- 回执冲突（如 commit job exit=128 与 git log 中提交已存在矛盾）以持久化落盘工件为权威裁决，并在最终报告中显式标注不可靠回执。

## Counterexamples
- 同一闸门在当前 HEAD 上仍 exit 非零 → 失败报告是现行的，必须做补齐重提路径，不得宣布其为过期。
- 工件尚未在任何分支提交/合并、也无当前 PASS 回执 → 不存在新旧矛盾，直接按指令执行工作。
- 报告的核验对象是另一棵树/临时 index，无法与当前工件对齐 → 必须先读取核验器实际引用的那个版本再裁决，不能直接以 HEAD 内容下结论。
- 失败涉及闸门机制本身（如报告之后闸门实现变更、校验逻辑不同）→ HEAD 内容读取不能作废报告，须先 diff 闸门逻辑。
