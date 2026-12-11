---
title: 受管 push：先按沙盒可执行性定形命令（默认 cwd + git -C <lane> push），备好 A.5 清单后再发 push 闸审查
scenario: 在 lane 工作树里走 RULE-AI-28 push 闸：review_admission(kind=git_push) 取得 PASS 后用 execute_command 推送（多会话共享主仓、宿主沙盒生效）。
root_cause: push 闸的资格按命令文本与检出目录精确绑定，而命令的可执行形式又受宿主沙盒可写根约束；两者没有在发起审查前一次性对齐。A.5 清单是 PR 必需检查但不在本地 R9 门禁里，发现晚了。
solution: |
  发起 push 审查前先一次性定形：
  1) 先备好 A.5 清单（docs/governance/submissions/<日期>-<名>.json，恰覆盖全部变更路径，含清单与回执自身）并以 `python scripts/check_architecture_submission.py --base <main> --head HEAD` 严格 PASS；清单/回执是文档提交，放在代码提交之后，避免文档提交作废在途审查。
  2) 用最廉价的写探针确认主仓 .git 是否可写：带 workdir=<lane> 时通常不可写。
  3) 命令形式用默认 cwd + `git -C <lane 绝对路径> push origin <branch>`；review_admission 传完全相同的 command 字符串、workdir 传 lane 工作树、scope=tree；执行推送时不传 workdir 参数，命令逐字一致。
  4) 推送前再核一次远端 main 是否仍等于受理时的 push_remote_commit。
evidence: "写探针：execute_command(workdir=<lane 工作树>) 对主仓 .git 下临时文件 touch → “Operation not permitted”（2026-11-27 约 00:53）。按本姿势执行：evidence://v1/3234b4a9c6b711b39e0fed5d3402829307209471a0d1f4cd27e2f75fe9a0fb52（push exit 0，[new branch]）。A.5 严格 PASS：evidence://v1/2b230b0c428531f4b65b7ee8af73d93f40fcd233ad1e252650a8e96f6f461eaf。"
tags: [review_admission, git_push, sandbox, lane, a5, r9]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-27T01:15:53.880703+08:00"
updated_at: "2026-11-27T01:15:53.880703+08:00"
---

背景：2026-11-27 lane-0072effa 推送 PR #143 时连续作废两次在途 push 审查（subagent_da7c2decacdf 的 PASS 对应 `git push origin <branch>`，subagent_209797318349 对应旧 head）。

机制（代码锚点）：
1) review_host_admission._effective_push_workdir：命令必须 shlex 后首词是 git（或规范的 `git -C <repo> push …`）；`cd <lane> && git push …` 会被判 push_wrapper_not_verified，多段命令另有 compound_protected_shell_requires_split_commands。
2) tools/sandbox.py macos_writable_roots：可写根 = workdir 参数 + /tmp + ~/.cache 等。带 workdir=<lane 工作树> 时主仓 .git（/…/llm-first-loop-mirror/.git，含 worktree 的 gitdir 与远端跟踪引用）不在可写根内 → 实测 touch 探针 Operation not permitted；而推送成功后 git 要更新 refs/remotes/origin/<branch>，照此执行会“远端已收、本地非零退出”。
3) 资格按 (dest, command 文本摘要, 内容 sha) 精确消费；git_push 带 paths 即分批评审，全量增量估算 ≤ 3600s 时被拒（push_batch_full_review_required），须 scope=tree 整量 start。
4) A.5 架构提交审查是 main 的必需检查：PR diff 内须恰有一个 docs/governance/submissions/*.json，其组件 paths 恰好覆盖全部变更路径（含清单自身）；控制机制组件须 control_machinery=true 并引用 G1–G4 声明（relationship ∈ reuse/replace/new_authority）。

适用边界：宿主沙盒 macOS sandbox-exec + lane 工作树；其他平台或 isolation 配置不同时需重新做写探针。