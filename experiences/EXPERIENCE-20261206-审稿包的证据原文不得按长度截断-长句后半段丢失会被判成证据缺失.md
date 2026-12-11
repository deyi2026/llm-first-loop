---
title: 审稿包的证据原文不得按长度截断——长句后半段丢失会被判成证据缺失
scenario: LFL 推广班次 d142（2026-12-06 早班）内容审稿：B1 首版把论文证据行截断到 210 字符。论文第 174 行（三个角色叠加的完整句约 290 字符）后半段「and answer other users' questions from the stored copy (a shared cache)」被截掉，子代理判 B03 FAIL「证据截断，未见共享缓存与交付对象表述」；第 187 行同样因截断被判 B07 FAIL「证据未含 OpenAI 声明部分」。
root_cause: 用固定字符数截断证据行，而论文的关键限定语常在长句后半段（并列的第三个角色、第二个厂商的声明），截断后子代理看到的证据不支持正文的完整声称。
solution: "证据行按完整行给出，不做长度截断。包体积超预算时改用「证据块 ID + 包末尾统一给出块全文」的结构，并保证块内每一行完整——不要靠截断单行来控制体积。本班改为完整行 + 区间后，B1 四包 24/24 PASS。当前性验证：生成审稿包后跑 `python3 -c \"import pathlib,re; [print(p, max(len(l) for l in p.read_text(encoding='utf-8').splitlines() if l.strip().startswith('论文 L')))\" docs/promotion/receipts/*research/r1_pkg*.md`，任何证据行长度不应等于截断阈值（210）；复现：把论文第 174 行截断到 210 字符后重跑，子代理会判 B03 FAIL。"
evidence: docs/promotion/STATUS-20261206-daily142.md 第 6 节；首版 B1_1/B1_2/B1_3/B1_4 共 10 条 FAIL 的理由全部含「证据截断/未见/未含/无据」字样；修正后 B1 四包 24/24 PASS（子代理 7780025b7690 / 54b3603d739f / d41b2ba22fcd / 68120a89b077）。
tags: [审稿包, 证据截断, 假FAIL, 子代理, 推广班次]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-06T08:42:10.710831+08:00"
updated_at: "2026-12-06T08:42:10.710831+08:00"
---