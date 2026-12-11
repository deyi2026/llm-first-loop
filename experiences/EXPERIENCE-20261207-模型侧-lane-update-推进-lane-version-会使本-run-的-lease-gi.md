---
title: 模型侧 lane_update 推进 lane version 会使本 Run 的 lease git_cas 失配（effect/读盘全被 task_lane_cas_conflict 拒绝）；只有受管 task_git_commit 推进 CAS
scenario: "已签发 lane lease 的开发 Run 中，需要把一个文件纳入 lane 声明路径（Owner 已批准）。直接调用 lane_update 追加 paths 成功（v3→v4），但随后 execute_command 与真实读盘一律被 [任务授权拒绝] task_lane_cas_conflict 拒绝，无法继续开发。"
root_cause: "签名绑定的是 (lane_version, head_sha) 的 CAS 快照；lane_update 是账本写但不推进绑定，签发范围因此失配。"
solution: "不重试、不绕行、不借其他会话代写。判据是 (lane.version, lane.head_sha) != execution.git_cas（task_execution.py:129、v13_review_recovery.py:205），而 _advance_git_cas 全仓只在 tools/builtin/task_git_commit.py:143 被调用——只有受管提交推进绑定 CAS。正确动作：停止 effect 写入，向 Owner 提精确最小再签发申请：先 revoke 旧 lease（issue-lane 在会话锁内 _require_no_active_binding），再以 repo scripts/host_task_lease_issuer.py --mode lane-request 生成当前 lane 快照的未批准请求（30 分钟新鲜、签发时快照须仍一致），Owner TTY 输入 APPROVE <sha 前12位>；签发后同会话同工作树起新 Run，并把所有会推进 lane version 的动作（verify_ref 挂载、冻结、返工）排到受管提交之后或交 Host 侧执行，避免二次失配。"
evidence: "本会话真实回执：lane_update version=4 status=active head=9dd4ffe86154；随后 execute_command 与两次真实 read_file 均 [任务授权拒绝] task_lane_cas_conflict（未启动子进程）；同一时段 search_files / task_get / lane_queue_status 仍成功（未被同一门禁覆盖）。代码定位：src/llm_loop/tools/task_execution.py:72（_advance_git_cas 定义）、:122-131（CAS 校验）、src/llm_loop/tools/v13_review_recovery.py:205（同一判据）、src/llm_loop/tools/builtin/task_git_commit.py:143（唯一调用点）。文档佐证 docs/governance/LANE-TASK-LEASE-ENTRY-20261126.md「stale CAS … remains denied」「do not silently rebind a session」。"
tags: [lane, task_lease, git_cas, lane_update, fail-closed, re-sign]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-07T14:52:29.028491+08:00"
updated_at: "2026-12-07T14:52:29.028491+08:00"
---