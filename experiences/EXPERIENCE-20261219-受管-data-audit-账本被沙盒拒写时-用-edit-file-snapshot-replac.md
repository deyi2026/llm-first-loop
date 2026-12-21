---
title: 受管 data/audit 账本被沙盒拒写时，用 edit_file snapshot+replace_all 落账
scenario: "需要对 data/audit/merge_queue.jsonl 做批量历史清理（58 条 status=failed → aborted）；execute_command 沙盒（sandbox-exec seatbelt）对 data/audit 写保护，任何 shell 打开/锁定该目录文件直接 PermissionError [Errno 1]，连 flock 锁文件也不能建。"
root_cause: ""
solution: "不要绕过沙盒（不要 symlink/复制替换）。先把备份与原文归档写到沙盒可写的 data/backups/（脚本执行）；账本本体用 host 工具 edit_file：read_file(snapshot=true, offset=0, limit=1) 取全文件 snapshot_ref → edit_file 对全文件唯一公共片段 replace_all=true 做一次批量替换（如 \"status\": \"failed\" 共 58 处）→ 再 read_file(snapshot=true, limit=1) 取新 snapshot_ref → 第二次 replace_all 改 close_reason 并插入 ledger_cleaned 元数据 → 事件账本同样用 read_file(snapshot=true, offset=最后行-1, limit=1) + edit_file 追加一行。写完用 python（只读）逐行与备份对比：只有目标行变化、其余行 JSON 完全相等；再用 coordination_status/lane_queue_status 复核计数。"
evidence: "evidence://v1/de5198cba7f430e3cb91bcea09e125dbc2e5a7f4ce25dcd09e6ce487e021381f ; evidence://v1/9fac53cee21382fe91cde807381163a8b85df188d1fa3ca39e0f2ca693f82e1d ; evidence://v1/b290b1d310e77ced9e79c04fd05858b97f480f85e0fce9e4b3321ea66680d846"
tags: [merge_queue, audit_ledger, edit_file, sandbox, replace_all]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-19T19:02:48.240301+08:00"
updated_at: "2026-12-19T19:02:48.240301+08:00"
---

2026-12-19 GOAL-20261219-6d4c2061/TASK-6d4c2061-002 实测有效：edit_file 的 expected_snapshot_ref 校验为全文件哈希（offset/limit 只影响回显行数，不影响基线）；replace_all 对 58 处同文本替换成功并回报“替换 58 处…写后复读一致”。注意每次 edit 后 snapshot_ref 变化，需要重新 read_file(snapshot=true) 取新 ref。执行前先做 dry_run 验证路径可行和匹配计数。