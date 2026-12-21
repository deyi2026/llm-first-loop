---
title: 分支追加新路径提交会使 A.5 覆盖率门禁失败：必须在同一 base..head 范围补 manifest
scenario: "PR 分支已通过 A.5 架构提交审查（manifest 覆盖原改动路径），随后在同一分支追加修改新文件的 commit（如修复 CI flake 触及 job_registry.py/test_job_registry.py）；新 CI 的 A.5 只需 6s 就失败：coverage: missing changed path ...。"
root_cause: ""
solution: 在 base..head 范围内新增或扩展 docs/governance/submissions/<date>-<topic>.json，为每个新变更路径建 component（manifest 自身也要列为 component），并配 declaration（g1-g4）；提交后本地跑 python scripts/check_architecture_submission.py --base <base_sha> --head <head_sha> 验证 PASS 再 push。不要只改已有 component 的 paths 而漏掉 manifest 自身路径。
evidence: "PR #204 追加 job_registry 修复提交后 A.5 报 missing changed path 'src/llm_loop/tools/builtin/job_registry.py' / 'tests/unit/test_job_registry.py'；补 20261221-sandbox-tty.json 组件后通过。PR #205 首提交即带 docs/governance/submissions/20261221-scheduler-inbox-atomic.json（含 manifest 自身路径），本地 checker PASS 且 CI A.5 6s pass（run 50813370727/job 156816974016）。"
tags: [A.5, architecture_submission, CI, manifest, coverage]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-21T21:53:56.997521+08:00"
updated_at: "2026-12-21T21:53:56.997521+08:00"
supersedes: [EXPERIENCE-20261128-a-5-架构提交审查门禁-pr-必须附带覆盖全部-diff-文件的-submissions-mani]
---

适用边界：仓库使用 scripts/check_architecture_submission.py 作为 PR 机械门禁时（base..head 全部变更路径必须被 manifest 的 components 精确覆盖，且 manifest 文件本身也属于变更路径）。关键步骤：1) 列出 base..head changed paths；2) 新增/扩展 manifest，每个路径一个 component，manifest 自身建 component，control_machinery=true 时补 declaration_id 与 g1-g4；3) 提交后本地运行 checker 验证；4) push 后看 A.5 job。反例：只给新增源码/测试建 component 而漏掉 manifest 路径本身；或只改旧 manifest 但声明路径集与 changed paths 不完全一致。