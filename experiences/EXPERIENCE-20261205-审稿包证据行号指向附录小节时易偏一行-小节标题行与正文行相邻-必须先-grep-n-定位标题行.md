---
title: 审稿包证据行号指向附录小节时易偏一行：小节标题行与正文行相邻，必须先 grep -n 定位标题行
scenario: 第 140 期 R2 窄复审包里，D5（附录 A 实为九个小节、正文合并两条）的证据行号写成 1002 与 1004，关键词用「End-user harness modifications」与「Task selection using reference models」。生成脚本的关键词窗口校验直接报 WINDOW_FAIL，因为这两个词是小节标题，实际在第 1001 行与第 1003 行，1002/1004 是小节正文。
root_cause: 附录小节的标题行与正文行相邻，按「小节序号对应的行」直觉推号会落到正文行上；缺少生成时的窗口命中校验就会把错行号带进审稿包。
solution: 生成审稿包时对每条证据做「关键词窗口能否命中」的机械校验（_mk_r2pkg_d140.py 的 WINDOW_FAIL），命中失败就改行号而不是放过。附录/表格类证据先 grep -n 定位标题行或数据行，再写行号；不要按「标题下一行就是正文」的直觉推。
evidence: "docs/promotion/receipts/d140research/_mk_r2pkg_d140.py 首次运行输出 WINDOW_FAIL [('D5', 1002), ('D5', 1004)]；改为 1001/1003 后 WINDOW_FAIL []；paper_2611.37957v1.lines.txt 第 1001 行为 End-user harness modifications、第 1003 行为 Task selection using reference models。"
tags: [promotion, review-package, line-number, appendix]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T13:40:34.423836+08:00"
updated_at: "2026-12-05T13:40:34.423836+08:00"
---