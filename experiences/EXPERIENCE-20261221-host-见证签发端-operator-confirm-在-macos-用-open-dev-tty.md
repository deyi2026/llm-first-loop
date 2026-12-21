---
title: "Host 见证签发端 operator_confirm 在 macOS 用 open('/dev/tty','r+') 抛 OSError → operator_confirmation_unavailable；改 reader/writer 两开后同命令成功"
scenario: "已装 /Library/Application Support/LFL-HostIssuer/bin/issuer.py（sha256 00b576b1…）以 UID462 运行 --mode issue-verify-receipt-resume：前置校验（请求摘要/审查原文/罪据/Lane/义务）全部通过，最终返回 {\"decision\":\"HOLD\",\"reason\":\"operator_confirmation_unavailable\"}，无法输入 APPROVE。"
root_cause: "operator_confirm 用 open(\"/dev/tty\", \"r+\") 单开；macOS 的控制终端不是可 seek 设备，Python 文本更新模式打开失败并抛 OSError，被 issuer 折叠为 operator_confirmation_unavailable。不是权限问题（同 UID462 对 /dev/tty 的只读/只写单开可用）。"
solution: "把 operator_confirm 改为读写两个独立 open：with open(\"/dev/tty\", encoding=\"utf-8\") as reader, open(\"/dev/tty\",\"w\",encoding=\"utf-8\") as tty: ... reply=reader.readline()（stdin 仍留给请求字节）。改后同一命令 35 秒内完成交互并签发（00:02:25）。修复已以 issuer-tty-afb5721cfc5c.py 形式装在 bin/；上游 scripts/premerge_host_snapshot_issuer.py 仍为旧写法（00b576b1），重装/升级前应把该修复纳入源码并用同一场景实测。"
evidence: "23:54 用户终端 HOLD operator_confirmation_unavailable；00:01:34 /Library/Application Support/LFL-HostIssuer/bin/issuer-tty-afb5721cfc5c.py 出现（51297 B，仅 operator_confirm 差异，注释 \"A controlling terminal is not seekable\"）；00:02:25 信封签发 verify-receipt-resume-e78aa790ab873ad4-…json sha256 06c9c935182c799abe40ee8ad6093e4e7f64cd9223bb4b7b0c31f8c7141d013a；/var/log/system.log sudo[6744] USER_PROCESS 00:01:50 ttys004 → DEAD_PROCESS 00:02:25；回执 data/verification/n1-n8-owner-actions-20261220/receipts/b1-witness-verify-receipt.md"
tags: [host-issuer, dev-tty, macos, operator-confirm, verify-receipt-witness]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-21T00:21:19.941735+08:00"
updated_at: "2026-12-21T00:21:19.941735+08:00"
---