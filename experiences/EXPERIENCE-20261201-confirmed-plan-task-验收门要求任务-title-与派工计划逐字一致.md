---
title: confirmed_plan_task 验收门要求任务 title 与派工计划逐字一致
scenario: 收到 confirmed_plan_task 派工（READY/ACCEPT token 验收），需创建任务、执行只读验收命令并以真实回执完成子 Goal
root_cause: task_evidence_ready 门禁按 title 逐字匹配已确认计划，多余括号后缀破坏匹配
solution: task_create/后续修订时 title 必须与派工 task.title 原文逐字一致；证据用自动持久化的 execute_command Evidence ref
evidence: "evidence://v1/4e2433cbee2d90ab97b8ec2d9a460213c01bfbcd2f5b522e8f312bd52ce5af51（真实命令回执）；本次会话：title 含括号后缀时 update_goal 被拒 plan_task_evidence_missing；仅修订 title 为「验收 T1：只读命令回执」后 update_goal 成功 complete"
tags: [goal, plan-task, evidence-gate, title-exact, update_goal]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-01T11:29:06.726840+08:00"
updated_at: "2026-12-01T11:29:06.726840+08:00"
---

LFL confirmed_plan_task 派工验收门（plan_goal_gate.py task_evidence_ready）要求：goal 任务图中 done+verified 任务必须至少一条 title 与已确认计划 task.title 逐字相同。自行为 title 追加说明后缀（如括号内补充命令详情）会导致 update_goal(complete) 被拒，reason_code=plan_task_evidence_missing，且错误码不直接暴露是 title 差异。
正确姿势：1) task_create 的 title/acceptance 严格照派工原文，不加不减；2) 若已建任务 title 不一致，用 task_update 仅改 title（done 任务不可 claim，直接改即可，status/evidence/acceptance 不动）；3) evidence_refs 必须是 evidence://v1/... 真实回执引用（execute_command 回执自动持久化为 Evidence，可 list_evidence/search_evidence 找 ref）；4) 核对 task_get 显示 verification=verified 后再 update_goal。