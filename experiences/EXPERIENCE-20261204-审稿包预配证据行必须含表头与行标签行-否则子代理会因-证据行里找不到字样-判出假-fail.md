---
title: 审稿包预配证据行必须含表头与行标签行，否则子代理会因「证据行里找不到字样」判出假 FAIL
scenario: LFL 推广班次把审稿任务从「自由通读」改成「预配证据的定点 ITEM 清单」之后，审稿包本身的证据行范围成了新的失败源：ITEM 里只给数据行、不给表头行与行标签行，子代理在证据行里找不到正文声称的「Table 1」「独立重复」「D_1」等字样，于是判 FAIL——而正文本身完全正确。d138 一班之内因此产生 3 次假 FAIL：①ITEM-06 正文写「三次独立重复」与 E_1/E_2/E_3，证据行只给 1146 到 1154（Table 12 的数据行），漏了 1140 到 1144 的表头「Independent repeats and 95% CIs」「Runs 1/2/3」「Mean ± 95% CI」；②ITEM-08 正文写「Table 1 里 D_1 为 +2.5 与 +2.0」，证据行只给 125 到 133，漏了第 99 行的表头「Table 1」与第 124 行的行标签「Failure deletion ( D_k )」；③R2 的 DIFF-1 核 Table 1 符号对应时，证据行给了 E_1/E_3/N_1/N_3 四组，漏了 E_2（108 到 110）与 N_2（118 到 120）两组，子代理判「E_2/N_2 缺失」。三次都要额外一轮补核才能闭环。
root_cause: ""
solution: 生成预配证据的 ITEM 清单时，证据行范围按「一个完整表格单元」取，而不是按「正文提到的那个数值所在的行」取：①表头行必须入包（Table N 的表号行、列名行、Note 行）；②行标签行必须入包（Error insertion / Neutral insertion / Failure deletion 这类分组标签行）；③正文提到 k 个同类数值时，k 组的证据行都要给，不能只给首尾两组；④正文位置行号必须用脚本从当前稿件派生，不手写（d138 的 ITEM-06 把正文位置写成第 43 行，实际在第 45 行）。判 FAIL 时的处置顺序：先核「正文是否真的错」，再核「审稿包是否漏给证据行」——后者在本班 3 次里都成立，因此改稿前必须先确认 FAIL 的根因在哪一侧。
evidence: d138 班次实测：r1_findings_d138.md 记录 ITEM-06 与 ITEM-08 两条 FAIL 经核实为审稿包缺陷（正文第 45、49 行原文含「三次独立重复」「E_1 为 −4.6 ± 0.90」「Table 1 里 D_1 为 +2.5 与 +2.0」）；r2_findings_d138.md 记录 DIFF-1 的 FAIL 为 R2 包漏给 E_2/N_2 证据行，补核包 r2_mini_d138.md 经子代理 subagent_9428dd262b03 判 MINI-1 PASS、MINI-2 PASS（论文第 109、110、119、120 行分别为 −5.7、−6.0、−3.8、−3.0）。
tags: [推广班次, 内容审稿, 审稿包, 定点核对, 假FAIL, 证据行范围]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-04T20:40:14.226909+08:00"
updated_at: "2026-12-04T20:40:14.226909+08:00"
---