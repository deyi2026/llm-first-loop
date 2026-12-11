---
method_id: supplement-evidence-required-sibling-task-when-create-flag-immutable-blo-e5340198841b
name: supplement-evidence-required-sibling-task-when-create-flag-immutable-blocks-goal
description: 目标收口被门禁以证据缺项类 reason 拦截，且根因是某个已 done 任务在创建时漏传了『仅创建期可设』的证据必填标志（task_update 可写字段里没有它，原记录不可补改）：修复空间不是改原记录、不是重跑点名命令、也不是改账本，而是在同一 Goal 内补建一条合规任务——先查 frontier 防重复，title/acceptance 照派工原文逐字，显式传 evidence_required=true，再复用原任务已 verified 的同一 evidence:// 引用走正常 claim→done→release→complete；原任务保持 done 终态。核心分诊：缺陷字段若在 update 可写契约中→走记录级字段补丁；不在（仅创建期参数）→补 sibling 任务。用『标志不可变＋证据已 verified』两个当时可见事实，把修复从开放探索压成一次补建加引用复用。
aliases: 漏传必填参数事后补救, 收口被拦怎么救, 旧任务改不了的补法, 同一目标补一条验收任务再复用证据, 别重跑命令直接引用旧回执
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:127:e550791c11e62d9614fe
evidence_refs: learning:learn:f92dc655a683
created_at: 2026-12-01T12:31:33.338379+08:00
updated_at: 2026-12-01T12:31:33.338379+08:00
---
## Trigger
收口类写操作（如 update_goal complete）被门禁以证据缺项类机器可读 reason（如 plan_task_evidence_missing）拒绝；被点任务已 done 且其真实证据引用已 verified；缺陷是 task_create 时漏传/false 传了 evidence_required 这类仅创建期可设的标志，而 task_update 契约不含该字段。

## Discriminator
当时可见的三条事实即可定局：①门禁 reason 直接命名『证据缺项』这一要求类别；②该标志只出现在 task_create 参数面，update 可写字段契约中没有它——『改原记录』分支在发出调用前即可排除；③原任务的 evidence 引用已 verified，门要的是『存在一条 evidence_required=true 且 done+verified 的任务』，不是新的执行输出。frontier 计数还直接给出『是否已有满足条件的任务』。

## Short path
- 读门禁拒绝回执的 reason_code，确认缺失要求是证据必填而非别的类别 → 未知量：缺陷能否在原记录上修复
- 一次定向查 task_update 可写字段契约与门禁规则定义面，确认该标志仅创建期可设 → 排除改记录分支，未知量变为：不动 done 终态如何满足门
- 查任务 frontier 与原证据状态：无满足条件任务且证据已 verified → 未知量：新任务该引用什么
- 在同一 Goal 内 task_create 唯一补充任务：title/acceptance 照派工原文逐字、显式传 evidence_required=true
- claim → in_progress → 引用同一 evidence:// 原回执 → done（evidence_verification=verified）→ release claim
- update_goal complete；原任务保持 done，不重跑命令、不改账本；根因另存经验库（save_experience）而非任务账本

## Stop conditions
- update_goal complete 成功回执到达即停止，不做额外确认动作
- frontier 已显示存在逐字一致＋证据必填＋done/verified 的任务 → 直接复用收口，不重复创建
- 发现证据本身未 verified 或引用失效 → 本方法不适用，需真实产出新证据

## Verification
- 完成回执引用的 evidence ref 与原任务回执为同一引用
- 补充任务 title/acceptance 与派工原文逐字一致（收口门按原文差分校验）
- 原 done 任务未被重开/改写，账本无任何变更

## Counterexamples
- 缺陷是可更新展示字段（如 title 非逐字）：走 update 单字段补丁，不补新任务——分诊依据是缺陷字段是否在 update 可写契约中
- 证据本身未 verified 或缺失：必须真实执行点名只读命令产出新证据，补任务＋旧引用救不了，否则是伪造
- 门禁 reason 属其他类别（依赖未满足、字段格式改写等）：先按 reason 分诊到对应出口，不默认补任务
- goal 契约官方出口是登记为非证据必需的辅助任务或明确允许 waive：按官方出口走，不强行补验收任务
