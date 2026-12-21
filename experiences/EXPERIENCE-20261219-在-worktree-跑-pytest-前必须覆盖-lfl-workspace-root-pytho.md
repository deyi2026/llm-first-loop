---
title: 在 worktree 跑 pytest 前必须覆盖 LFL_WORKSPACE_ROOT/PYTHONPATH，否则测的是 .releases 旧代码
scenario: 在 llm-first-loop-mirror 的 lane worktree 或 main 检出 worktree 里跑 pytest/ruff 验证改动。
root_cause: 宿主环境变量 LFL_WORKSPACE_ROOT 与 PYTHONPATH 指向当前部署的 release 快照（.releases/&lt;sha&gt;），sitecustomize 会把该 src 前插 sys.path。
solution: "跑之前显式 export LFL_WORKSPACE_ROOT=<目标 worktree> 与 PYTHONPATH=<目标 worktree>/src，并用主仓 .venv/bin/python（3.13；/usr/bin/python3 是 3.9，跑不动本仓）。先执行 `python -c \"import llm_loop; print(llm_loop.__file__)\"` 确认导入源指向目标 worktree，再跑测试。"
evidence: "本会话实测：默认 env 下 `python3 -c \"import llm_loop; print(llm_loop.__file__)\"` 解析到 ~/Project/llm-first-loop-mirror/.releases/07bb3562db5c…/src/llm_loop/__init__.py；覆盖两个变量后解析到 lane worktree 的 src；tests/web 810 passed 与 ruff 均在覆盖后的环境执行。"
tags: [pytest, worktree, environment, verification, llm-first-loop]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-19T16:36:48.125668+08:00"
updated_at: "2026-12-19T16:36:48.125668+08:00"
---