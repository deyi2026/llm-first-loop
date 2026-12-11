---
title: lane_update 会使当前 Run 的 lane 绑定失效，且 re-claim 不能刷新；受管提交前必须先规划好路径形式
scenario: 在带 lane 账本 + 受管 Git（task_git_commit）的仓库里推进一个隔离 worktree 的交付。lane 用「dir/」尾斜杠形式登记目录路径，受管提交被 git_lane_path_denied 拒绝；改用 lane_update 把路径改成「dir/**」后，同一个 Run 立刻对 execute_command（含纯只读命令）和 task_git_commit 全面返回 task_lane_cas_conflict，re-claim（expected_paths 已对齐新版本）也无法恢复。
root_cause: lane 账本版本与 Run 级 lane 绑定是两份状态：lane_update 只推进账本，Run 绑定在 Run 启动时固定且无自动重取/复验路径（设计 §5.2 要求的「同 Owner/Goal/Task/worktree 无真实冲突的变更自动重新读取并 CAS」在现行程序中未实现）。同时 lane_open 接受的路径形式（dir/）与 managed_git 校验接受的形式（dir/** 或精确相等）不一致，属跨模块合同缺口。
solution: |
  两条独立事实，需分别处理：
  
  1) 路径形式：managed_git.py 的 _paths_checked（约 179-183 行）只接受两种 lane 路径——与请求路径「精确相等」，或 declared 以「/**」结尾且请求路径以 declared[:-3]+'/' 为前缀。ledger 里常见的「dir/」尾斜杠形式（tests/、docs/governance/receipts/ 等）无法通过受管提交校验。**登记 lane 目录路径时直接用 dir/**，避免事后 lane_update。**
  
  2) 绑定失效：lane_update 推进 ledger 版本后，当前 Run 持有的 lane 绑定即失效，且不限于写操作——纯只读 execute_command 也会被 task_lane_cas_conflict 拦下（未启动子进程）。claim_task/renew_task 不能刷新 Run 级绑定；只有新 Run 才会绑定新版本（对应设计 F02「C53 扩范围后旧 Run 不能继续，C54 重启绑定新版本才完成」）。
  
  因此：**把路径形式在 lane_open 时一次写对**，把 lane_update 留到确实需要且能接受 Run 重建的时点；若已触发，用 task_once + wake=true 排程让新 Run 接续，并在排程正文写「哨兵+完成判据+核验动作」而非可重放步骤清单，同时明确「严禁再次 lane_update」以免新 Run 再次自锁。
evidence: "2026-12-06 本会话实测：lane-854319e9 v2 paths 含 \"skills/lfl-trusted-delivery/\" → task_git_commit 回执 git_lane_path_denied（无副作用，HEAD 仍 1e4a00dfc80d、index 空）；lane_update(expected_version=2, paths 改 dir/**) 回执 version=3；随后 task_git_commit 与纯只读 execute_command 均回执 task_lane_cas_conflict（未启动子进程）；claim_task(expected_paths 对齐 v3) 成功 token=CLM-e5452a082575#1 generation=1 后，execute_command 仍 task_lane_cas_conflict。managed_git.py:154-183 源码（refs/heads/main）确认两种接受形式。"
tags: [lane, managed_git, task_git_commit, CAS, worktree, 受管提交, 路径合同]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-06T21:08:59.119559+08:00"
updated_at: "2026-12-06T21:08:59.119559+08:00"
---