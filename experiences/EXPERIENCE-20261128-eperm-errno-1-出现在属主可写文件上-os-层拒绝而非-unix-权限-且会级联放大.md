---
title: EPERM(Errno 1) 出现在属主可写文件上 = OS 层拒绝而非 Unix 权限，且会级联放大
scenario: "2026-11-28 LFL 会话：submit_evolution 对 data/audit/evolution_suggestions.jsonl（yyj:staff 600，无 flags，仅 com.apple.provenance xattr）append 报 PermissionError Errno 1；同实例 execute_command shell 以 yyj 运行、读正常、且 wrapper 警告\" sandbox-exec 被拒、auto 降级 none\"；命令闸因审计记录写不进而对所有涉审计目录的破坏性命令 fail-closed 硬阻断（P2-5），形成连环阻断。"
root_cause: "当前实例启动上下文对审计路径无 OS 层写授权（候选：macOS App Management TCC 归属、外层沙箱 profile 变化），fail-closed 审计闸把\"账本写不进\"放大为\"破坏性操作全拦\"的连环阻断。"
solution: 先按 Errno 1 vs 13 分层定位，再对照 mtime 找实例差异，最后用用户终端对照实验锁定 TCC/沙箱归属；修复靠重启或授权，不靠 chmod。
evidence: ""
tags: [diagnostics, macos, tcc, sandbox, audit, fail-closed, ep]
source: {}
status: active
record_kind: lesson
verification_state: unverified
created_at: "2026-11-28T23:58:52.329895+08:00"
updated_at: "2026-11-28T23:58:52.329895+08:00"
---

诊断顺序：(1) ls -lO 查 flags 排除 uchg/schg；(2) 核对属主/模式（600 yyj 可写）；(3) 关键区分：EACCES(13)=Unix 权限，EPERM(1)=沙箱/TCC 等 OS 层拦截；(4) 用文件 mtime 对照（17:54 有实例成功写入 vs 23:37+ 当前实例 EPERM）推断实例启动上下文差异；(5) 让用户在原启动上下文（其终端）对同目录建/删探针文件做归属对照。处置：按原方式重启运行时，或给宿主 app 补 App Management/全盘访问授权；修复前避免一切需写审计记录的破坏性命令——会被 fail-closed 硬拦，探测命令应避开审计目录与 rm。