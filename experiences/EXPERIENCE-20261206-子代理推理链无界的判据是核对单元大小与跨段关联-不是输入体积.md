---
title: 子代理推理链无界的判据是核对单元大小与跨段关联——不是输入体积
scenario: LFL 推广班次 d142（2026-12-06 早班）：三个 MiniMax-M4 审稿子代理 finish_reason=length 失败，输入分别只有 4280 / 6960 / 9312 token，输出 16000 全部用于推理。失败的是「B 合并包（53 条、3 组判据）」「A 块 ID 引用包（19 条，证据在包末尾需跨段关联）」「B1 首版（24 条）」。
root_cause: 推理链无界的触发条件不是输入 token 数（本班最小失败输入仅 4280），而是「需要跨段关联证据」与「一个包内多组判据」——它们让模型必须先重建证据上下文再逐条判，推理预算被前置消耗。
solution: 任务书必须同时写三条：①每条内联证据原文（不引用包末尾的块 ID，避免跨段关联）；②核对单元 ≤1 个句子；③每包 ≤6 条、判据单一（一个包只判一类问题）。本班改成「内联最小完整证据单元 + 句子级 + 每包 4-8 条」后，所有子代理在 2 轮内收敛、tokens_out 降到 311-7994。
evidence: docs/promotion/STATUS-20261206-daily142.md 第 6 节「子代理失败 5 次」：subagent_81e0eb6375c9（输入 6960/输出 16000）、subagent_47a195c00a02（9312/16000）、subagent_e01711bce0c1（4280/16000）；改版后 A 组 4 包 21/21、B1 四包 24/24、B2 9/9、B3 19/20。
tags: [子代理, finish_reason_length, 推理预算, 审稿包设计, MiniMax-M4]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-06T08:42:01.564069+08:00"
updated_at: "2026-12-06T08:42:01.564069+08:00"
---