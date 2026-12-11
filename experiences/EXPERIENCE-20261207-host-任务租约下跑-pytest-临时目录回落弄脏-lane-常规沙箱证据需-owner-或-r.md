---
title: Host 任务租约下跑 pytest：临时目录回落弄脏 Lane，常规沙箱证据需 Owner 或 R9 提供
scenario: LFL 会话 Run 绑定 Host 任务租约后，需要在隔离 Lane 工作树上跑回归测试；既有用例里有真实写 /tmp 的用例，或 pytest 的临时目录不可用。
root_cause: 租约沙箱只保证任务根可写，而 pytest/tmp_path 与既有用例默认依赖系统临时目录；子代理会话不是 Lane owner，被授权层拒绝。
solution: 按「做法」一节：租约内 pytest 显式 --basetemp 到 Lane 内临时目录并在跑后清理；用基线代码同沙箱对照区分环境失败与候选回归；常规沙箱证据拿不到时如实标未满足并请 Owner 终端运行或走官方 R9，不用子代理绕沙箱、不提前标 done。
evidence: "evidence://v1/64b70b2d918e3b5c11423db7bf835f86645148a1a73a089ed2ce469e2c1d33b7（/tmp Operation not permitted）；evidence://v1/99ab2a27cf5177be36c2699259302300ff6f3ac32338556213a06a8ecb32136d（基线同沙箱同样 2 失败，LFL env source=release）；subagent_c3c6fde0e6fb 回执 task_owner_session_mismatch；GOAL-20261207-6546fb4f checkpoint 第 5 次"
tags: [host-task-lease, pytest, lane-worktree, sandbox, regression, owner-boundary]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-07T18:18:49.510558+08:00"
updated_at: "2026-12-07T18:18:49.510558+08:00"
---

适用：会话 Run 绑定 Host 任务租约（TrustedTaskExecution）时需要在 Lane 工作树上跑 pytest 做回归，而部分既有用例依赖可写的 /tmp。

事实（2026-12-07 实测，lane-3f55a240，租约 lease-3f567e8d…）：
1. 带租约的沙箱是「写隔离到任务根」：/tmp、$TMPDIR、/var/folders 均不可写（`echo x > /tmp/f` → Operation not permitted）。真实写 /tmp 的用例会环境性失败，并非候选引起。
2. Python tempfile 找不到可写临时目录时会把 pytest 的 tmp 基目录回落到 cwd（Lane 工作树根出现未跟踪的 pytest-of-yyj/），直接弄脏 Lane，破坏后续 lane_worktree_dirty / 交付路径校验。
3. cwd 不可写时 pytest 启动即 FileNotFoundError(No usable temporary directory found)。
4. spawn_subagent 不能替 owner 会话在 Lane 上执行命令：子会话得到 task_owner_session_mismatch（未启动子进程）。这是 owner 边界在正确工作，不要换通道绕过。
5. read_file 在租约下被限定在任务文件根（task_file_root_not_authorized），shell 读不受限。
6. 任何 lane_update 改变 lane version 后，当前租约的 git_cas 失配，本 Run 的命令权限随即失效。

做法：
- 租约内 pytest 一律加 `--basetemp=<Lane 内临时目录> -p no:cacheprovider` 并设 PYTHONDONTWRITEBYTECODE=1；跑完用 `find <dir> -type f -delete` + `-depth -type d -empty -delete` 清掉，再核 `git status --short | wc -l` 为 0。
- 对照「是否候选引起」：同一沙箱、cwd 在可写目录，用 `--rootdir <release 检出> -c <release>/pyproject.toml <release>/tests/...` 对未改动基线跑同一批用例，并核回执里的 `LFL env source` 指向预期的那份源码。
- 「常规沙箱全绿」这类证据若带内拿不到，如实标为未满足并请 Owner 在本机终端跑同一条命令，或由官方 R9 全量提供；不要标 done。

边界：只适用于「环境不可写」导致的失败；真实的用例失败仍需修复。