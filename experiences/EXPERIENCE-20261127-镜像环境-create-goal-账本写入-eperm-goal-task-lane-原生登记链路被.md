---
title: 镜像环境 create_goal 账本写入 EPERM——Goal/Task/Lane 原生登记链路被宿主写边界阻断
scenario: 在 llm-first-loop-mirror 镜像环境（macOS 宿主）中用原生工具 create_goal 登记独立 Goal；HEAD/分支读取正常，但账本写入被拒。
root_cause: 宿主沙箱允许读但拒绝 LFL 安装目录 data/audit 账本写入；audit 账本不可写又触发命令闸对破坏类操作的 fail-closed 阻断，形成级联。
solution: 不重试硬闯、不伪造回执；把「创建失败+原因+实测证据」如实回告用户；标注该环境下 Goal/Task/Lane 登记链路被宿主写边界阻断，需宿主侧放宽 data/audit 写权限或提供可写 LFL_HOME 后恢复。
evidence: create_goal 两次 EPERM 回执（.goals.jsonl.67144.6be44d527a9441c683c09fc5bbe07e33.tmp / .0c9e02b3f8b44e4680a587bd19ade697.tmp）；execute_command 硬阻断回执 E6_CATASTROPHIC_HARD；verify_path_scope write scope=None 全量；git rev-parse 实测 HEAD=25b5820aaf3202bc06711727d65d88c03083c0f1 分支 fix/host-lease-acceptance-20261126 可读。
tags: [create_goal, EPERM, sandbox, audit-ledger, fail-closed, mirror-env]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T00:01:16.236020+08:00"
updated_at: "2026-11-27T00:01:16.236020+08:00"
---

现象：create_goal 两次调用均失败，PermissionError [Errno 1] Operation not permitted 写 ~/Project/llm-first-loop-mirror/data/audit/.goals.jsonl.<pid>.<uuid>.tmp（重试后确定性复现）。execute_command 对 data/audit 的写探针被安全硬阻断（E6_CATASTROPHIC_HARD）：破坏类操作审计记录无法写入，按 fail-closed 阻断——与 create_goal 同源。verify_path_scope 显示会话写 scope 为全量（None），排除会话级限制；EPERM 来自宿主进程 OS 级沙箱对镜像目录 data/audit 的写边界。连带影响：task_create/lane_open 依赖 goal_id，链路在第一步即断。适用条件：llm-first-loop-mirror 镜像环境、宿主 macOS 沙盒。应对：不伪造登记回执；如实报告创建失败；若任务必须完成登记，需人工修复宿主沙箱对 LFL 账本目录的写权限后重试。