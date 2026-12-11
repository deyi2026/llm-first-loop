---
title: confirmed_plan_task 验收任务必须显式 evidence_required=true（漏传致 complete 被拦且不可事后补改）
scenario: confirmed_plan_task 派工的子 Goal 验收：task_create 创建验收任务后，正常执行只读命令、登记真实 evidence 并置 done+verified，但 update_goal complete 仍报 plan_task_evidence_missing。
root_cause: ""
solution: "task_create 登记计划验收任务时必须显式 evidence_required=true；漏传时在同一 Goal 内补建一条 evidence_required=true、title/acceptance 逐字一致的验收任务，复用原真实 evidence:// 引用走正常 claim/done/release/update_goal 流程，原任务保持 done 终态（程序允许非证据必需的终态辅助任务）。"
evidence: "本会话 2026-12-01：GOAL-PLAN-a1ceb6632efd2ac0638ba6a648468764-T1 首次 update_goal complete 被 plan_task_evidence_missing 拦截（title/acceptance 逐字一致、evidence verified 仍拦）；按纠偏指示补建 TASK-T1-002（evidence_required=true）复用 evidence://v1/a8a429a9a28b5d30522beabd5d9c8c831971b78ee0abb5ca8d7ea902229beacc 后 update_goal complete 成功回执为证。对照组：同日 T1 任务（GOAL-PLAN-150340935ff4e0d590b4e462e7bc6147-T1）task_create 显式传 evidence_required=true，一次通过。"
tags: [plan-task-gate, task_create, evidence_required, update_goal, update_goal, plan_task_evidence_missing, 验收门]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-01T12:12:26.184345+08:00"
updated_at: "2026-12-01T12:12:26.184345+08:00"
---

现象：confirmed_plan_task 派工（kind=confirmed_plan_task）下 update_goal complete 被计划验收门拦截，reason_code=plan_task_evidence_missing，即使 title/acceptance 逐字一致、evidence_refs 为已 verified 的 evidence://v1/ 引用仍被拦。根因（独立只读核对 plan_goal_gate.py 确认）：门禁检查子任务创建时 task_create 的 evidence_required 标志必须为 true；派工文本只约束 title/acceptance 逐字一致，而 evidence_required 是执行侧义务，漏传不报错但 complete 必拦。task_update 不支持改 evidence_required，故不能靠补丁修旧任务。修正姿势：在同一子 Goal 内正式 task_create 新任务（title/acceptance 与原计划逐字一致，evidence_required=true），正常 claim→in_progress→done(复用原真实 evidence:// 引用，verified)→release→update_goal complete；原任务保持 done 终态。要点：confirmed_plan_task 派工的 task_create 必查三要素——title 逐字、acceptance 逐字、evidence_required=true 显式传参；被门禁拦截后先核对门禁实际判据再动作，不做无依据盲试。