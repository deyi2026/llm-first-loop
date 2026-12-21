---
title: 同十个输入的不设防运行成功 N 次不能写成被拦的任务后来证明能成功
scenario: d183 期写论文转述时，把「同一批 10 个输入的不设防运行有 6 次成功」写成「governor 拦掉了后来证明能成功的任务」。R1-B 判 FAIL（内容级夸大 a 类：未核验事实写成已证明）。
root_cause: 把「同一输入上另一次采样的成功」当成「被拦运行本来会成功」的反事实证明。
solution: "按论文原话改回：「同 10 个输入的不设防运行有 6 次成功——论文说不能据此认定被拦的运行本来会成功，也测不出误停率」。引用这类对照时保留「模型自己采样，无法归因」的限定。当前性验证：先 grep -n \"cannot tell which interrupted runs would have succeeded\" docs/promotion/receipts/d183research/paper_2612.29384.lines.txt 确认论文原话行号仍在，再对照稿件该措辞是否仍写着「不能据此认定…」。"
evidence: docs/promotion/STATUS-20261220-daily183.md 第6步 R1-B FAIL；论文第 820–825 行（we cannot tell which interrupted runs would have succeeded）；修订 L187。
tags: [promotion, 审稿, 夸大, d183]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-20T10:18:58.751772+08:00"
updated_at: "2026-12-20T10:18:58.751772+08:00"
---