---
title: MiniMax-M4 等 always_on_effort 推理模型下，发现式审稿子代理会以 finish_reason=length 失败——改「父代理预列核对项 + 子代理只判定 + 包瘦身 + 输出极简」
scenario: 派独立审稿子代理核对长文（正文全文 + 论文全文 + LFL 源文件）时，任务写成「逐条核对四类内容并给判定」的发现式审查。
root_cause: minimax/MiniMax-M4 的 reasoning control 为 always_on_effort，推理本身占用输出预算；发现式审查需要在读完 100KB+ 证据后自行归纳，推理量远超 16000 输出 token 上限，最终 finish_reason=length 且未产出任何有效文本。包大小本身不是主因（包 B 133KB 与重切后 B2 47KB 都失败），主因是任务形态。
solution: 把发现式审查改成判定式审查：父代理先自己列出待核对项（每条给出正文位置与证据位置），子代理只做逐条 PASS/FAIL 判定、不再自己发现新问题；审稿包从 133KB 瘦身到约 20KB（只内联正文 + 被引证据行，不内联论文全文）；输出要求写死「第一行 SUMMARY、中间每条一行结论、末行 FINAL VERDICT，总长不超过 3000 字，不要复述原文、不要写推理过程」。调整后三次子代理（20 条预列核对项、5 处修订验证、6 项最终回归）全部一次成功。
evidence: 2026-12-08 d148 早班实测：subagent_a12c7a985967（包 133KB，4 部分任务）rounds=19 tokens_out=34070、推理消耗 16000 → finish_reason=length 失败；重切后 subagent_d32fde32fb7e（包 47KB）rounds=3 tokens_out=16264、推理消耗 16000 → 同样失败。改为父代理预列核对项后：subagent_d6c45f1613c4（20 条预列项，包 20KB）rounds=2 tokens_out=6563 成功；subagent_9b8c4ece4d85（5 处修订验证 + 4 项回归）成功；subagent_eb3a98327f65（6 项最终回归）成功。对比：同样 always_on_effort 的 R1-A（包 110KB，但任务为「逐条核对数值断言」非发现式）rounds=20 tokens_out=34917 一次成功——说明关键变量是任务形态而非包大小。
tags: [子代理, 审稿, MiniMax-M4, finish_reason=length, 任务分工, RULE-AI-25]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-08T08:52:22.507390+08:00"
updated_at: "2026-12-08T08:52:22.507390+08:00"
---