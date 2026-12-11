---
title: 计划验收门要求 task_create 显式 evidence_required=true；漏传无原位修正，需受管纠偏任务
scenario: "confirmed_plan_task 派工：task_create 登记验收任务后，按 verified evidence 关联并 update_goal complete，仍被计划验收门以 reason_code=plan_task_evidence_missing 拦截（title/acceptance 逐字一致、evidence:// 回执真实且 verified 均成立）。"
root_cause: task_create 的 evidence_required 默认 false；计划验收门要求该任务字段的 evidence 通道就绪（task_evidence_ready=True），漏传即缺失，且 task_update schema 无该字段无法原位补正。
solution: "task_create 登记计划验收任务时必须显式传 evidence_required=true；若已漏传，无原位修正入口（task_update 无该字段），按受管授权在同子 Goal 内创建一条 title/acceptance 逐字一致且 evidence_required=true 的纠偏任务，复用已验证的真实 evidence:// 引用（不重跑命令），走 claim→done→update_goal 正常收口并保留原任务历史。"
evidence: "2026-12-02 GEN480 T2 实测：TASK-T2-001 漏传后 update_gate 报 plan_task_evidence_missing；审计核验 child_matches=True/evidence verified/digest 匹配，唯一不满足项 task_evidence_ready=False 由 evidence_required 缺省导致；TASK-T2-002 带 evidence_required=true 复用同一 evidence://v1/f508d2c93f33023ec62a94c8c7dcdc54cf61f9bb880cd74b89d1dae6ba01755c 后 update_goal complete 成功。"
tags: [goal, plan_task, evidence_required, task_create, acceptance_gate]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T17:51:47.519282+08:00"
updated_at: "2026-12-02T17:51:47.519282+08:00"
---