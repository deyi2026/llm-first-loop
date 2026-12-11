---
title: web_fetch 正文抽取会整段丢块：规范类原文须取原始字节并按结构核对
scenario: "需要引用外部仓库的契约/规范文件（CLAUDE.md、AGENTS.md、协议规范）原文并据此产出模板或结论时，web_fetch 返回的 [extract] strip 正文丢失整段内容：vibeOS 的 CLAUDE.md（603 行 / 57,666 字节）抽取版在硬规则第 3 条后直接跳到目录表（丢掉第 4–7 条），第 12000 字符处 \"defaults (DHCP)\" 直接接 \"/roots*.txt\"，中段缺失。若照抽取版转述会漏掉整条硬规则。"
root_cause: ""
solution: "先看结构、再取原文：curl 取 raw 原始字节（raw.githubusercontent.com），用 `awk '/^#{1,6} /{printf \"%d\t%s\n\", NR, $0}'` 拿标题骨架与总行数，再用 `sed -n 'a,bp'` 逐段取目标小节；把抽取版与原文按条目数/行数对照（如硬规则 3 条 vs 7 条），差异即证明抽取有损。抽取版与 read_evidence 分页只能当线索，不能当原文引用。"
evidence: "本会话回执：web_fetch(https://raw.githubusercontent.com/DimitriFourny/vibeOS/main/CLAUDE.md) 返回 result_truncated=true；evidence://v1/d7ae87e28985dc394b98c3fc9030a6d5dc78deede39e4178571443d2ba5d34d6 分页 0–20000 字符中，第 1 页 \"Boot to desktop target:\" 之后直接接 \"reservations, placement)\"，第 4 页 \"defaults (DHCP)\" 之后直接接 \"/roots*.txt`)\"。同 URL curl 得 http=200 bytes=57666；标题骨架 11 个二级节、TOTAL_LINES=603；sed -n '1,23p' 显示 Hard rules 实为 7 条（抽取版只见 3 条）。"
tags: [web_fetch, 抽取有损, 原文核对, curl, 证据纪律]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-06T16:54:08.119394+08:00"
updated_at: "2026-12-06T16:54:08.119394+08:00"
---