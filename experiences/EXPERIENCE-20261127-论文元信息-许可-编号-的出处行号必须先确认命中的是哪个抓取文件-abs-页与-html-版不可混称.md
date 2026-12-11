---
title: 论文元信息（许可/编号）的出处行号必须先确认命中的是哪个抓取文件（abs 页与 HTML 版不可混称）
scenario: "LFL 推广第 119 期（2026-11-27 晚班）写稿：用 grep 在 arxiv_html_2611.25339.txt 里找到许可串「License: arXiv.org perpetual non-exclusive license」在第 27 行，随即把正文引用块与尾注都写成「论文 abs 页第 27 行标注」，台账出处也写成 arxiv_abs_2611.25339.txt:27；而 abs 抓取文件的第 27 行实为「Submission history」，abs 全文里唯一与许可相关的只是第 37 行的链接文字「view license」。R1 独立审稿子代理判 D5 为 P2a（出处指向错误文件＝事实错误），正文两处与台账一行都要改；R2 又查出该台账表头仍把许可与编号写成同取自 abs 页。"
root_cause: abs 与 HTML 两个同名语义的抓取文件行号不可互换，而我在写出处时按「论文页」这一语义词归并，把 HTML 文件的行号写成了 abs 页的行号；缺少一步「这条串出自哪个文件」的归属确认。
solution: 引用论文的许可、编号、提交日期这类元信息时，先确认 grep 命中的是哪个抓取文件（abs 页纯文本与 HTML 版纯文本的行号完全不同），再写行号；正文与台账使用同一个出处词（例如统一写「HTML 版纯文本第 27 行」），不要把两个文件都笼统称作「论文页」；写完用只读方式打开该文件该行确认该行确实含该串，再让台账与正文口径一致。
evidence: "docs/promotion/receipts/d119research/_d119_r2_changes.md（改动清单）；R1 子代理 subagent_a534b32263ed 判 D5=P2a；R2 子代理 subagent_6ad743fe755f 判 C1=REJECTED 并指出台账表头矛盾；实读对照 arxiv_html_2611.25339.txt:27 为许可串、arxiv_abs_2611.25339.txt:27 为 Submission history。"
tags: [推广班, 数值台账, 出处, 行号, 论文元信息, 审稿]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T20:29:39.908156+08:00"
updated_at: "2026-11-27T20:29:39.908156+08:00"
---