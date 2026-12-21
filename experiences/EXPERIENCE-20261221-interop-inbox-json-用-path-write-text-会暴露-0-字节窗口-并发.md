---
title: interop inbox JSON 用 Path.write_text 会暴露 0 字节窗口：并发读方 JSONDecodeError；改同目录 tmp+os.replace 原子写
scenario: "LFL 向 data/interop/lfl_to_dsh/pending 写 job 终态/定时通知 JSON，读方（interop watcher、测试、Web 面板）随时 glob pending/*.json 并 json.loads。CI parallel-2 偶发 tests/unit/test_job_registry.py::test_watcher_notifies_killed JSONDecodeError: Expecting value line 1 column 1 char 0（读到空文件），导致门禁与 managed-premerge-evidence 连锁失败。"
root_cause: "Path.write_text 先 open(...,'w') 创建/截断目标文件再写内容，文件一出现内容可能仍为空；轮询只检查文件存在即读取，存在读写竞态窗口。"
solution: "写入方改为同目录临时文件（前导点 + .tmp 后缀，O_CREAT|O_EXCL，uuid 后缀，mode 0o666 经 umask 收敛以保持 write_text 权限语义）+ os.replace 原子发布；异常时 finally 清理 tmp。读方只会在完整内容可见后看到 .json。回归测试 monkeypatch os.replace 做 spy：断言 dst 后缀 .json 且尚不存在、src 为同目录 .tmp、replace 前解析 tmp 内容为完整 JSON、发布恰好一次且无 .tmp 残留。已修 job_registry._notify_completion；scheduler._notify_via_interop 同型写法也已单独修复（分支 fix/scheduler-inbox-atomic-20261221）。当前性验证：grep -n \"os.replace(tmp, target)\" src/llm_loop/tools/builtin/job_registry.py src/llm_loop/core/scheduler.py 应两处命中；复现/回归：pytest tests/unit/test_job_registry.py::test_watcher_notifies_killed_publishes_inbox_file_atomically tests/unit/test_scheduler.py::test_notify_via_interop_publishes_inbox_file_atomically -q 应 2 passed。"
evidence: "PR #204 CI 失败日志 run 50786658523 job 156726329061（parallel-2 FAILED test_watcher_notifies_killed JSONDecodeError）；修复提交 9dcb46a06 + d87b8d58d 已合入 PR #204（merge 5a0bddfe5）；本地 pytest tests/unit/test_job_registry.py 12 passed、ruff/pyright static diagnostics PASS；scheduler 同型修复提交 3a874f0bd（pytest tests/unit/test_scheduler.py 22 passed、arch_guards 53 passed、ruff/pyright PASS）。"
tags: [原子写, os.replace, 并发读写, interop inbox, JSONDecodeError, flaky test, CI]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-21T20:58:44.799266+08:00"
updated_at: "2026-12-21T20:58:44.799266+08:00"
---