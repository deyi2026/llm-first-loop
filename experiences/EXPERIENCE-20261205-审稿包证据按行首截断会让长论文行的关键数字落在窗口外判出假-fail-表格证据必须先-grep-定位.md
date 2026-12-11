---
title: 审稿包证据按行首截断会让长论文行的关键数字落在窗口外判出假 FAIL；表格证据必须先 grep 定位数据行
scenario: "推广班内容审稿要给独立子代理一份「正文声称 + 论文证据原文 + 判据」的定点核对包。d139 第一版用 paper[行号-1][:230] 取证据片段。论文行 242（AUROC 0.898、98 条非抵抗轨迹）长约 700 字符，0.898 与 98 都在 230 字符之外。子代理于是逐条判 FAIL，理由写「证据截断，未见 98 与 50」。"
root_cause: 证据片段按「行首固定长度截断」是错的取证口径：论文的表格与结果行长短差异极大（d139 的行 200/202/205/242/304/313 都在 1000 字符以上），关键数字常在行尾。同理，按 sed 打印顺序推断表格数据行号会错位到表头行。
solution: "取证改为关键词窗口：对该 ITEM 关心的每个关键词，在论文行里 find 出位置后取前后各 150/170 字符（窗口里带 [行N @关键词] 标注）。表格类证据（Table 2/3/4/7）必须先 grep -n 定位真实数据行，不按 sed 打印顺序或表头行号推断——d139 的 Table 7 区间按打印顺序被推成 545/546，实际在 549/550/555。另外「全文扫」类任务（专扫两类夸大）不要给「无外部证据」的开放题，改为先抽出正文相关句子做成定点 ITEM，否则子代理无法核对且推理链无界。当前性验证：跑 python3 docs/promotion/receipts/d139research/_mk_reviewpkg2_d139.py 应输出 PKG_ITEMS=40；或对任一 ITEM 的证据行执行 grep -n <关键词> paper_2612.04649v1.lines.txt 确认该关键词确实存在于所标行号。"
evidence: d139 实测：R1（subagent_4466fe0a2c07）31 条判 17 PASS / 14 FAIL，14 条里 12 条理由是「证据截断，未见 XXX」；改成关键词窗口后 R1v2（subagent_528e1c173795）40 条判 38 PASS / 2 FAIL，剩余 2 条经 grep 实证同为审稿包缺陷（A14 区间实际在行 549/550/555 而非表头行 545/546；B04 缺作者行 61-65 与 cs.AI 出处）。R2 窄复审（subagent_272bba05b36b）2 条全 PASS。正文因审稿改动 0 处。回执 docs/promotion/receipts/d139research/r1_findings_d139.md、review_pkg_r1_d139.md、review_pkg_r1v2_d139.md、review_pkg_r2_d139.md。
tags: [审稿包, 子代理, 取证口径, 假FAIL, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T08:31:16.884104+08:00"
updated_at: "2026-12-05T08:31:16.884104+08:00"
---