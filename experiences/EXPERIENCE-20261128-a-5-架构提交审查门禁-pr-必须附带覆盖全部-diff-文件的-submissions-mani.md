---
title: A.5 架构提交审查门禁：PR 必须附带覆盖全部 diff 文件的 submissions manifest
scenario: 向 llm-first-loop 仓库提交含代码变更的 PR 时，CI 的 A.5 机械门禁（check_architecture_submission.py）失败：要求 diff（merge-base..head）中恰好包含一份 docs/governance/submissions/ 下的架构提交清单。
root_cause: ""
solution: "按 schema lfl.architecture_submission.v0.1 补写一份 submission manifest 并随 PR 提交。核心结构：submission_id（日期-主题）、summary、components[]（每组件：component_id、paths、control_machinery、owning_subsystem、disposition、evidence、verification_level、model_evidence_veto_recovery_exit、rollback_route）、declarations=[]。关键覆盖规则：所有 components[].paths 的并集必须恰好等于 diff 文件集合（每个文件恰好归入一个组件），且 manifest 自身路径也要列入其中一个组件的 paths。"
evidence: "修复前：gh pr checks 155 显示 A.5 fail（10s）；本地复现 exit=2 found 0；补 manifest（cc2eb925b）后 CI pass（12s，run 46129488635）。任务账本 task-state:08052477-5709-4401-810e-4dbd6b585d22 记录全链。"
tags: [A5-gate, governance-manifest, CI, llm-first-loop]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-28T20:50:32.936417+08:00"
updated_at: "2026-11-28T20:50:32.936417+08:00"
---

现象：PR CI 中"A.5 架构提交审查（机械 presence/coverage）"10 秒即红，错误为 expected exactly one changed architecture-submission manifest under docs/governance/submissions/; found 0。修复路径：1) 本地跑同一脚本 python scripts/check_architecture_submission.py --base <merge-base> --head <branch-tip> 快速复现（比看 CI 日志快）；2) 参考最近一份 manifest（如 20261126-cpu-retraction-overlay.json，schema=lfl.architecture_submission.v0.1）确认结构；3) 关键约束=components[].paths 的并集必须覆盖 diff 的全部文件且各 path 只出现一次（含 manifest 自身路径），即"恰好一个 manifest + 全覆盖"；4) 按 diff 文件的功能分组拆 components（每组件含 control_machinery/owning_subsystem/disposition/evidence/verification_level/model_evidence_veto_recovery_exit/rollback_route），evidence 引用真实凭证（R9 job id、审查 child_id+candidate sha）；5) 提交后 CI 复跑 pass（12s）。附带教训：本地复现脚本时 base/head 用真实 sha；gate 对 control_machinery=true 的组件不额外拒绝（纯机械 presence/coverage 不查内容语义）。